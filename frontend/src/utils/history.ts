import type { LedgerEntry } from "../types";

interface FormatOptions {
  /** BCP 47 locale; defaults to the browser's. */
  locale?: string;
  /** IANA timezone; defaults to the browser's (the user's local time). */
  timeZone?: string;
}

const valid = (iso: string | null | undefined): Date | null => {
  if (!iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
};

/** The moment the user submitted a message, as an ISO 8601 UTC string (what the History stores). */
export function submissionTimestamp(now: Date = new Date()): string {
  return now.toISOString();
}

/** Short, readable local date and time for a History entry, e.g. "30 Nov 2026, 18:42:05"; null if unknown. */
export function formatSubmittedAt(iso: string | null | undefined, { locale, timeZone }: FormatOptions = {}): string | null {
  const date = valid(iso);
  if (!date) return null;
  return new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
    timeZone,
  }).format(date);
}

/** The full form for the tooltip, including the timezone, e.g. "Monday, 30 November 2026 at 18:42:05 GMT+5:30". */
export function fullSubmittedAt(iso: string | null | undefined, { locale, timeZone }: FormatOptions = {}): string | null {
  const date = valid(iso);
  if (!date) return null;
  return new Intl.DateTimeFormat(locale, { dateStyle: "full", timeStyle: "long", timeZone }).format(date);
}

/**
 * Apply what the server recorded for a user message (its submission time and model) to that entry only.
 * The server's time wins when present (it is the one stored in the History); entries are never added or reordered.
 */
export function recordSubmission(
  entries: LedgerEntry[],
  entryId: string | null,
  recorded: { submitted_at?: string | null; model?: string | null }
): LedgerEntry[] {
  if (!entryId) return entries;
  let changed = false;
  const next = entries.map((entry) => {
    if (entry.id !== entryId) return entry;
    const at = recorded.submitted_at && valid(recorded.submitted_at) ? new Date(recorded.submitted_at).toISOString() : entry.at;
    const model = recorded.model || entry.model;
    if (at === entry.at && model === entry.model) return entry;
    changed = true;
    return { ...entry, ...(at ? { at } : {}), ...(model ? { model } : {}) };
  });
  return changed ? next : entries;
}

// ---- grouping by day (History tab presentation) -----------------------------------------------------------------

export type LedgerRow =
  | { type: "day"; key: string; label: string }
  | { type: "entry"; entry: LedgerEntry; /** Position in the whole History (1-based), unchanged by grouping. */ number: number };

/** The local calendar day of a moment as "YYYY-MM-DD" (en-CA formats that way); null if unknown. */
export function dayKey(iso: string | null | undefined, { timeZone }: { timeZone?: string } = {}): string | null {
  const date = valid(iso);
  if (!date) return null;
  return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone }).format(date);
}

/** "Today", "Yesterday", otherwise e.g. "Mon, 30 Nov" (with the year when it is not the current one). */
export function dayLabel(iso: string, now: Date = new Date(), { locale, timeZone }: FormatOptions = {}): string {
  const key = dayKey(iso, { timeZone });
  if (key === dayKey(now.toISOString(), { timeZone })) return "Today";
  if (key === dayKey(new Date(now.getTime() - 86_400_000).toISOString(), { timeZone })) return "Yesterday";
  const date = valid(iso)!;
  const sameYear = new Intl.DateTimeFormat("en-CA", { year: "numeric", timeZone }).format(date) ===
    new Intl.DateTimeFormat("en-CA", { year: "numeric", timeZone }).format(now);
  return new Intl.DateTimeFormat(locale, { weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }), timeZone }).format(date);
}

/**
 * The History in its original order with a day heading wherever the day changes. Only user messages carry a time,
 * so ALFRED's replies and notes belong to the day of the message before them. Entries before the first dated one
 * get no heading. Nothing is added to, dropped from or reordered in the list of entries.
 */
export function groupLedgerByDay(entries: LedgerEntry[], now: Date = new Date(), options: FormatOptions = {}): LedgerRow[] {
  const rows: LedgerRow[] = [];
  let current: string | null = null;
  entries.forEach((entry, index) => {
    const key = dayKey(entry.at, options);
    if (key && key !== current) {
      current = key;
      rows.push({ type: "day", key, label: dayLabel(entry.at!, now, options) });
    }
    rows.push({ type: "entry", entry, number: index + 1 });
  });
  return rows;
}

// ---- the conversation header and entry presentation (History tab) -------------------------------------------------

export interface ConversationSummary {
  /** The first thing the user said, tidied and shortened: what this conversation is about. */
  title: string;
  /** Messages in the conversation (user and ALFRED; notes are not counted). */
  messages: number;
  /** When the user sent the first message (ISO 8601), if known. */
  startedAt: string | null;
}

const collapse = (text: string) => text.replace(/\s+/g, " ").trim();

/** Shorten at a word boundary where possible: "Remind me to call the doctor tomorrow at nine and…". */
export function truncateTitle(text: string, max = 64): string {
  const clean = collapse(text);
  if (clean.length <= max) return clean;
  const cut = clean.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.5 ? cut.slice(0, space) : cut).replace(/[\s.,;:!?-]+$/u, "")}…`;
}

/**
 * Title, size and start of the current conversation, for the header above the History. Null when the user has not
 * said anything yet (the empty state is shown instead).
 */
export function conversationSummary(entries: LedgerEntry[]): ConversationSummary | null {
  const first = entries.find((entry) => entry.role === "user");
  if (!first) return null;
  const text = collapse(first.text);
  const title = text !== "" ? truncateTitle(text) : first.images && first.images.length > 0 ? "Question about an image" : "Conversation";
  return {
    title,
    messages: entries.filter((entry) => entry.role !== "system").length,
    startedAt: valid(first.at) ? new Date(first.at as string).toISOString() : null,
  };
}

/** "3 messages" / "1 message". */
export const countLabel = (n: number): string => `${n} message${n === 1 ? "" : "s"}`;

/** A message this long is folded behind "Show more" so one long answer cannot push the rest out of view. */
export const LONG_ENTRY_CHARS = 700;
export const LONG_ENTRY_LINES = 12;
export function isLongEntry(text: string): boolean {
  return text.length > LONG_ENTRY_CHARS || text.split("\n").length > LONG_ENTRY_LINES;
}

/** A system note that reports a failure ("Error: Could not reach ..."); returns the message without the prefix. */
export function errorMessageOf(entry: Pick<LedgerEntry, "role" | "text">): string | null {
  if (entry.role !== "system") return null;
  const match = /^error:\s*([\s\S]*)$/i.exec(entry.text.trim());
  return match ? match[1].trim() || "Something went wrong." : null;
}
