import type { ActivityEvent, TraceStep } from "../types";

const quoted = /'([^']+)'/;
const toolName = (detail: string) => quoted.exec(detail)?.[1];

function findOpen(events: ActivityEvent[], name: string | undefined, statuses: ActivityEvent["status"][]): number {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.kind === "tool" && e.name === name && statuses.includes(e.status)) return i;
  }
  return -1;
}

/**
 * Fold one response's backend trace into the running activity list. Nothing is invented: every
 * event comes from a trace step the orchestrator emitted (tool selection, confirmation,
 * result, memory notes, errors). The backend does not report durations, so none are shown.
 */
<<<<<<< HEAD
export function applyTrace(previous: ActivityEvent[], steps: TraceStep[], idPrefix: string, at?: string): ActivityEvent[] {
  const events = previous.map((e) => ({ ...e }));
  // `at` is when this page received the steps (the backend does not timestamp them); omitted keeps events unchanged.
  const add = (event: Omit<ActivityEvent, "id">) => events.push({ ...event, ...(at ? { at } : {}), id: `${idPrefix}-${events.length}` });
=======
export function applyTrace(previous: ActivityEvent[], steps: TraceStep[], idPrefix: string): ActivityEvent[] {
  const events = previous.map((e) => ({ ...e }));
  const add = (event: Omit<ActivityEvent, "id">) => events.push({ ...event, id: `${idPrefix}-${events.length}` });
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc

  for (const { stage, detail, duration_ms } of steps) {
    const name = toolName(detail);
    const durationMs = typeof duration_ms === "number" && duration_ms >= 0 ? duration_ms : undefined;
    switch (stage) {
      case "tool_selected": {
        const tool = detail.replace(/^Selected tool:\s*/, "");
        add({ name: tool, kind: "tool", status: "pending" });
        break;
      }
      case "confirmation_required": {
        const i = findOpen(events, name, ["pending"]);
        if (i >= 0) events[i] = { ...events[i], status: "waiting", approval: "required" };
        break;
      }
      case "confirmed": {
        const i = findOpen(events, name, ["waiting"]);
        if (i >= 0) events[i] = { ...events[i], status: "pending", approval: "approved" };
        break;
      }
      case "declined":
      case "abandoned": {
        const i = findOpen(events, name, ["waiting"]);
        if (i >= 0) events[i] = { ...events[i], status: "failed", approval: "declined", detail: stage === "declined" ? "Declined" : "Not confirmed, skipped" };
        break;
      }
      case "tool_denied": {
        const i = findOpen(events, name, ["pending"]);
        if (i >= 0) events[i] = { ...events[i], status: "failed", detail: "Not permitted" };
        else add({ name: name ?? "tool", kind: "tool", status: "failed", detail: "Not permitted" });
        break;
      }
      case "tool_result": {
        const failed = /failed/.test(detail);
        const i = findOpen(events, name, ["pending", "running"]);
        const text = failed ? detail.replace(/^'[^']+' failed:\s*/, "") : undefined;
        if (i >= 0) events[i] = { ...events[i], status: failed ? "failed" : "completed", detail: text, durationMs };
        break;
      }
      case "tool_activity": {
        // Phase 7: what the action did (e.g. a computer action, where, its risk and whether it was verified).
        const i = findOpen(events, name, ["completed", "failed"]);
        if (i >= 0) events[i] = { ...events[i], detail: detail.replace(/^'[^']+'\s*/, "") };
        break;
      }
      case "computer_cancelled": // Phase 7: the user cancelled computer actions in progress
        add({ name: "computer", kind: "tool", status: "failed", detail });
        break;
<<<<<<< HEAD
      case "scheduled": // a reminder or task was saved: the sentence ALFRED says for it
        add({ name: "Scheduled", kind: "schedule", status: "completed", detail });
        break;
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
      case "memory_retrieved":
      case "memory_restored":
      case "memory_saved":
        add({ name: "Memory", kind: "memory", status: "completed", detail });
        break;
      case "vision": // Phase 6: images attached to (or still in view for) this request
      case "workspace_image": // a Workspace image used for this request
      case "workspace_image_choice": // ALFRED asked which Workspace image was meant
        add({ name: "Vision", kind: "vision", status: "completed", detail });
        break;
      case "error":
      case "limit_reached":
        add({ name: stage === "error" ? "Error" : "Limit reached", kind: "error", status: "failed", detail });
        break;
    }
  }
  return events;
}

/** 240ms, 1.4s, 12s, 1m 05s. */
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 10_000) return `${(ms / 1000).toFixed(1)}s`;
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
}
<<<<<<< HEAD

// ---- presentation helpers (Activity panel) ---------------------------------------------------------------------

/** A short clock time for a step, e.g. "18:42:05" (the user's local time); null when unknown. */
export function formatClock(iso: string | null | undefined, { locale, timeZone }: { locale?: string; timeZone?: string } = {}): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZone }).format(date);
}

/** Details longer than this (or spanning lines) are folded behind "Show more" so one long error cannot flood the list. */
export const LONG_DETAIL_CHARS = 140;
export const isLongDetail = (detail: string | undefined): boolean => !!detail && (detail.length > LONG_DETAIL_CHARS || detail.includes("\n"));

export interface ActivityGroup {
  /** The request the steps belong to ("turn-3", "cancel-3"): the event ids are `<key>-<n>`. */
  key: string;
  label: string;
  events: ActivityEvent[];
  at?: string;
  /** Sum of the measured tool times in this request (0 when none were reported). */
  durationMs: number;
  failed: number;
  /** Steps still pending, running or waiting for approval. */
  open: number;
}

const groupKey = (id: string) => id.replace(/-\d+$/, "");

function groupLabel(key: string): string {
  const turn = /^turn-(\d+)$/.exec(key);
  if (turn) return `Request ${turn[1]}`;
  if (key.startsWith("cancel")) return "Cancelled";
  return "Request";
}

/** Consecutive steps of the same request, in their original order. Nothing is dropped, merged or reordered. */
export function groupActivity(events: ActivityEvent[]): ActivityGroup[] {
  const groups: ActivityGroup[] = [];
  for (const event of events) {
    const key = groupKey(event.id);
    let group = groups[groups.length - 1];
    if (!group || group.key !== key) {
      group = { key, label: groupLabel(key), events: [], at: event.at, durationMs: 0, failed: 0, open: 0 };
      groups.push(group);
    }
    group.events.push(event);
    group.durationMs += event.durationMs ?? 0;
    if (event.status === "failed") group.failed += 1;
    if (event.status === "pending" || event.status === "running" || event.status === "waiting") group.open += 1;
  }
  return groups;
}

/** "3 steps · 1.4s · 1 failed" */
export function summarizeGroup(group: Pick<ActivityGroup, "events" | "durationMs" | "failed" | "open">): string {
  const n = group.events.length;
  const parts = [`${n} step${n === 1 ? "" : "s"}`];
  if (group.durationMs > 0) parts.push(formatDuration(group.durationMs));
  if (group.failed > 0) parts.push(`${group.failed} failed`);
  if (group.open > 0) parts.push(`${group.open} in progress`);
  return parts.join(" · ");
}
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
