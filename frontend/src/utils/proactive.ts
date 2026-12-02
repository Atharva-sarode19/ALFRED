import type {
  ExecutionStatus,
  ProactiveMode,
  ProactiveNotification,
  ProactiveTask,
  ProactiveTaskBody,
  Workflow,
} from "../types";

export const EXECUTION_LABEL: Record<ExecutionStatus, string> = {
  pending: "Starting",
  running: "Running",
  waiting_for_approval: "Waiting for approval",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  skipped: "Skipped",
  timed_out: "Timed out",
  interrupted: "Interrupted",
};

export const TRIGGER_LABEL: Record<string, string> = { schedule: "Schedule", condition: "Condition", manual: "Run now" };

export const MODE_LABEL: Record<ProactiveMode, string> = {
  agent: "Agent task",
  workflow: "Planned workflow",
  notify: "Notify only",
};

export const WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export type TaskTab = "all" | "once" | "recurring" | "monitor" | "failed";

export const TAB_LABEL: Record<TaskTab, string> = {
  all: "All",
  once: "One-time",
  recurring: "Recurring",
  monitor: "Monitors",
  failed: "Failed",
};

export type TaskGroup = "once" | "recurring" | "monitor";

export function taskGroup(task: Pick<ProactiveTask, "kind" | "schedule">): TaskGroup {
  if (task.kind === "monitor") return "monitor";
  return task.schedule?.kind === "once" ? "once" : "recurring";
}

const FAILED_STATUSES = new Set(["failed", "timed_out", "interrupted", "check_failed"]);

/** A task needs attention: disabled after failures, or its last run / check did not succeed. */
export function hasFailed(task: Pick<ProactiveTask, "state" | "last_status">): boolean {
  return task.state === "failed" || FAILED_STATUSES.has(task.last_status ?? "");
}

export function filterTasks<T extends Pick<ProactiveTask, "kind" | "schedule" | "state" | "last_status">>(tasks: T[], tab: TaskTab): T[] {
  if (tab === "all") return tasks;
  if (tab === "failed") return tasks.filter(hasFailed);
  return tasks.filter((t) => taskGroup(t) === tab);
}

/** One status word for the list: what is happening now takes precedence over configuration. */
export function taskStatusLabel(task: Pick<ProactiveTask, "enabled" | "state" | "kind" | "active_execution">): string {
  const active = task.active_execution?.status;
  if (active === "waiting_for_approval") return "Waiting for approval";
  if (active === "running" || active === "pending") return "Running";
  if (task.state === "failed") return "Failed";
  if (task.state === "completed") return "Completed";
  if (!task.enabled) return "Disabled";
  return task.kind === "monitor" ? "Watching" : "Scheduled";
}

/** "2 scheduled, 1 monitor" for the collapsed panel header. */
export function summaryLine(tasks: Pick<ProactiveTask, "kind">[]): string {
  const monitors = tasks.filter((t) => t.kind === "monitor").length;
  const scheduled = tasks.length - monitors;
  return `${scheduled} scheduled, ${monitors} monitor${monitors === 1 ? "" : "s"}`;
}

/** Local date and time, e.g. "Tue 1 Dec, 08:00"; "—" when there is none. */
export function formatLocal(iso: string | null | undefined, timeZone?: string, locale?: string): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(locale, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone,
  }).format(date);
}

export function browserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export type NotificationTone = "ok" | "fail" | "wait" | "info";

export function notificationTone(n: Pick<ProactiveNotification, "severity" | "kind">): NotificationTone {
  if (n.kind === "approval_required") return "wait";
  if (n.severity === "error") return "fail";
  if (n.severity === "success") return "ok";
  return n.severity === "warning" ? "wait" : "info";
}

/** Notifications that still need the user (an approval), first; then newest first. */
export function sortNotifications<T extends Pick<ProactiveNotification, "kind" | "id">>(items: T[]): T[] {
  return [...items].sort((a, b) => Number(b.kind === "approval_required") - Number(a.kind === "approval_required") || b.id - a.id);
}

/** The Activity card label for a workflow a proactive task started, e.g. "Proactive · Morning brief · Schedule". */
export function originLabel(w: Pick<Workflow, "origin">): string | null {
  const origin = w.origin;
  if (!origin || origin.kind !== "proactive") return null;
  const trigger = origin.trigger ? TRIGGER_LABEL[origin.trigger] ?? origin.trigger : null;
  return ["Proactive", origin.task_name, trigger].filter(Boolean).join(" · ");
}

/** How long a finished workflow took, from its own timestamps (null while it runs). */
export function workflowDurationMs(w: Pick<Workflow, "created_at" | "completed_at">): number | null {
  if (!w.completed_at) return null;
  const ms = Date.parse(w.completed_at) - Date.parse(w.created_at);
  return Number.isFinite(ms) && ms >= 0 ? ms : null;
}

// ---- the create / edit form ------------------------------------------------------------------

export type FormType = "once" | "daily" | "weekly" | "interval" | "monitor";

export interface FieldDef {
  key: string;
  label: string;
  kind: "text" | "number" | "select" | "multi";
  options?: string[];
  default?: string;
  required?: boolean;
}

/** Inputs for each implemented condition type (the server validates them again). */
export const CONDITION_FIELDS: Record<string, FieldDef[]> = {
  weather: [
    { key: "location", label: "Place", kind: "text", required: true },
    { key: "metric", label: "Measure", kind: "select", options: ["temperature", "feels_like", "wind_speed", "humidity_percent", "precipitation", "precipitation_probability"], default: "temperature" },
    { key: "operator", label: "When it is", kind: "select", options: ["below", "above"], default: "below" },
    { key: "threshold", label: "Threshold", kind: "number", required: true },
    { key: "units", label: "Units", kind: "select", options: ["metric", "imperial"], default: "metric" },
  ],
  web_results: [
    { key: "query", label: "Search for", kind: "text", required: true },
    { key: "max_results", label: "Results to compare", kind: "number", default: "5" },
  ],
  reminder_due: [],
  workflow_status: [
    { key: "workflow_id", label: "Workflow id", kind: "text", required: true },
    { key: "statuses", label: "Statuses", kind: "multi", options: ["completed", "failed", "cancelled", "waiting_for_approval"], default: "completed" },
  ],
  task_status: [
    { key: "task_id", label: "Tracked task #", kind: "number", required: true },
    { key: "statuses", label: "Statuses", kind: "multi", options: ["completed", "blocked", "cancelled", "in_progress", "pending"], default: "completed" },
  ],
};

export interface TaskForm {
  name: string;
  instructions: string;
  type: FormType;
  /** once: the local wall-clock time in `timezone`, as a datetime-local value ("2026-12-01T09:00"). */
  at: string;
  time: string;
  days: number[];
  everyMinutes: string;
  timezone: string;
  mode: ProactiveMode;
  readOnly: boolean;
  allowComputer: boolean;
  conditionType: string;
  /** Values as typed; multi-selects are comma-separated. */
  conditionParams: Record<string, string>;
  checkMinutes: string;
  cooldownMinutes: string;
  maxRuns: string;
}

export function emptyForm(timezone: string = browserTimeZone()): TaskForm {
  return {
    name: "",
    instructions: "",
    type: "daily",
    at: "",
    time: "08:00",
    days: [0, 1, 2, 3, 4],
    everyMinutes: "60",
    timezone,
    mode: "agent",
    readOnly: true,
    allowComputer: false,
    conditionType: "weather",
    conditionParams: defaultParams("weather"),
    checkMinutes: "30",
    cooldownMinutes: "60",
    maxRuns: "",
  };
}

export function defaultParams(type: string): Record<string, string> {
  return Object.fromEntries((CONDITION_FIELDS[type] ?? []).map((f) => [f.key, f.default ?? ""]));
}

/** "2026-12-01T09:00" for a moment as seen in `timeZone` (the datetime-local input's format). */
export function toZonedInput(iso: string, timeZone: string): string {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
    }).formatToParts(new Date(iso)).map((p) => [p.type, p.value])
  );
  const hour = parts.hour === "24" ? "00" : parts.hour;
  return `${parts.year}-${parts.month}-${parts.day}T${hour}:${parts.minute}`;
}

export function formFromTask(task: ProactiveTask): TaskForm {
  const base = emptyForm(task.timezone);
  const form: TaskForm = {
    ...base,
    name: task.name,
    instructions: task.instructions,
    mode: task.mode,
    readOnly: task.permissions.read_only,
    allowComputer: task.permissions.allow_computer,
    cooldownMinutes: String(Math.round(task.cooldown_seconds / 60)),
    maxRuns: task.max_runs ? String(task.max_runs) : "",
  };
  if (task.kind === "monitor" && task.condition) {
    const params = Object.fromEntries(
      Object.entries(task.condition.params).map(([k, v]) => [k, Array.isArray(v) ? v.join(",") : String(v ?? "")])
    );
    return {
      ...form,
      type: "monitor",
      conditionType: task.condition.type,
      conditionParams: { ...defaultParams(task.condition.type), ...params },
      checkMinutes: String(Math.round((task.check_interval_seconds ?? 60) / 60)),
    };
  }
  const s = task.schedule;
  if (!s) return form;
  return {
    ...form,
    type: s.kind,
    at: s.kind === "once" && s.at ? toZonedInput(s.at, task.timezone) : "",
    time: s.time ?? base.time,
    days: s.days && s.days.length ? s.days : base.days,
    everyMinutes: s.every_minutes ? String(s.every_minutes) : base.everyMinutes,
  };
}

const positiveInt = (value: string): number | null => {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : null;
};

/** Turn the form into the API body, or explain what is missing. The server validates everything again. */
export function buildBody(form: TaskForm): { body: ProactiveTaskBody } | { error: string } {
  const name = form.name.trim();
  if (!name) return { error: "Give the task a name." };
  const instructions = form.instructions.trim();
  if (form.mode !== "notify" && !instructions) return { error: "Say what ALFRED should do, or choose Notify only." };
  const body: ProactiveTaskBody = {
    name,
    instructions,
    mode: form.mode,
    timezone: form.timezone.trim() || null,
    permissions: { read_only: form.readOnly, allow_computer: !form.readOnly && form.allowComputer },
    max_runs: form.maxRuns.trim() ? positiveInt(form.maxRuns) : null,
  };
  if (form.maxRuns.trim() && body.max_runs === null) return { error: "Maximum runs must be a whole number." };

  if (form.type === "monitor") {
    const fields = CONDITION_FIELDS[form.conditionType];
    if (!fields) return { error: "Choose what to watch." };
    const params: Record<string, unknown> = {};
    for (const field of fields) {
      const raw = (form.conditionParams[field.key] ?? "").trim();
      if (!raw) {
        if (field.required) return { error: `${field.label} is required.` };
        continue;
      }
      if (field.kind === "number") {
        const n = Number(raw);
        if (!Number.isFinite(n)) return { error: `${field.label} must be a number.` };
        params[field.key] = n;
      } else if (field.kind === "multi") {
        params[field.key] = raw.split(",").map((s) => s.trim()).filter(Boolean);
      } else {
        params[field.key] = raw;
      }
    }
    const check = positiveInt(form.checkMinutes);
    if (check === null) return { error: "Check interval must be a whole number of minutes." };
    const cooldown = Number(form.cooldownMinutes || "0");
    if (!Number.isInteger(cooldown) || cooldown < 0) return { error: "Cooldown must be a whole number of minutes." };
    return {
      body: { ...body, kind: "monitor", condition: { type: form.conditionType, params }, check_interval_minutes: check, cooldown_minutes: cooldown },
    };
  }

  if (form.type === "once") {
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(form.at)) return { error: "Choose the date and time to run." };
    return { body: { ...body, kind: "scheduled", schedule: { kind: "once", at: `${form.at}:00` } } };
  }
  if (form.type === "interval") {
    const every = positiveInt(form.everyMinutes);
    if (every === null) return { error: "Repeat interval must be a whole number of minutes." };
    return { body: { ...body, kind: "scheduled", schedule: { kind: "interval", every_minutes: every } } };
  }
  if (!/^\d{1,2}:\d{2}$/.test(form.time)) return { error: "Choose the time of day." };
  if (form.type === "weekly") {
    if (form.days.length === 0) return { error: "Choose at least one day." };
    return { body: { ...body, kind: "scheduled", schedule: { kind: "weekly", time: form.time, days: [...form.days].sort() } } };
  }
  return { body: { ...body, kind: "scheduled", schedule: { kind: "daily", time: form.time } } };
}

/** PATCH cannot change a task's kind: drop it (the server rejects schedule/condition mismatches clearly). */
export function patchBody(body: ProactiveTaskBody): Partial<ProactiveTaskBody> {
  const rest: Partial<ProactiveTaskBody> = { ...body };
  delete rest.kind;
  return rest;
}
