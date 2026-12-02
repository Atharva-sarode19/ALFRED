export type AlfredState =
  | "idle"
  | "listening"
  | "processing"
  | "thinking"
  | "executing"
  | "speaking"
  | "error";

export interface TraceStep {
  stage: string;
  detail: string;
  /** Measured by the backend; only present on `tool_result` steps. */
  duration_ms?: number | null;
}

export interface PendingConfirmation {
  tool_name: string;
<<<<<<< HEAD
  /**
   * The call's raw arguments, as the server sends them. Internal data: never render or log it for the user (the
   * server holds the exact call and runs only that one; the client only answers yes or no, naming `call_id`).
   */
  arguments?: Record<string, unknown>;
=======
  arguments: Record<string, unknown>;
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  call_id: string;
  /** Speakable summary of the action, e.g. "I can save that note". */
  description?: string;
}

<<<<<<< HEAD
/** A reminder or scheduled task the backend has just saved, with the sentence ALFRED says for it. */
export interface ScheduledConfirmation {
  /** Stable per stored item ("reminder:42"): each key is spoken at most once. */
  key: string;
  kind: "reminder" | "task" | string;
  id: string;
  text: string;
  when?: string | null;
}

=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
export interface ChatResponse {
  session_id: string;
  response: string;
  trace: TraceStep[];
  pending_confirmation: PendingConfirmation | null;
<<<<<<< HEAD
  /** Reminders and scheduled tasks saved during this turn (absent on older servers). */
  scheduled?: ScheduledConfirmation[];
  iterations_used: number;
  /** Phase 8: the model that handled the turn (absent on older servers). */
  model?: string | null;
  /** Phase 8: the submission time the server recorded for the user's message (ISO 8601). */
  submitted_at?: string | null;
=======
  iterations_used: number;
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
}

export type LedgerRole = "user" | "alfred" | "system";

/** Phase 6: an image shown with a conversation entry (a local preview URL, never re-uploaded). */
export interface LedgerImage {
  url: string;
  name: string;
}

export interface LedgerEntry {
  id: string;
  role: LedgerRole;
  text: string;
  /** Phase 6: images the user attached to this message. */
  images?: LedgerImage[];
<<<<<<< HEAD
  /** Phase 8: when the user submitted this message (ISO 8601, UTC). Never the time ALFRED answered. */
  at?: string;
  /** Phase 8: the model that handled this message, once the server has reported it. */
  model?: string;
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
}

export interface FileInfo {
  id: string;
  name: string;
  media_type: string;
  size_bytes: number;
  char_count: number;
  uploaded_at: string;
}

export interface Reminder {
  id: number;
  title: string;
  notes: string | null;
  due_local: string;
  due_utc: string;
  timezone: string;
}

export type ActivityStatus = "pending" | "running" | "completed" | "failed" | "waiting";
export type ActivityApproval = "required" | "approved" | "declined";

/** One row in the Agent Activity panel, derived only from real backend trace steps. */
export interface ActivityEvent {
  id: string;
<<<<<<< HEAD
  /** Tool name for tool events, or a short label for memory/error/vision/schedule events. */
  name: string;
  kind: "tool" | "memory" | "error" | "vision" | "schedule";
=======
  /** Tool name for tool events, or a short label for memory/error/vision events. */
  name: string;
  kind: "tool" | "memory" | "error" | "vision";
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  status: ActivityStatus;
  approval?: ActivityApproval;
  detail?: string;
  /** Measured tool execution time (backend), when reported. */
  durationMs?: number;
<<<<<<< HEAD
  /** When this page first saw the step (ISO 8601); the backend does not timestamp trace steps. */
  at?: string;
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
}

export interface MemoryStatus {
  enabled: boolean;
  configured?: boolean;
  connected?: boolean;
  detail?: string;
  memories?: Record<string, number>;
}

export type TaskStatus =
  | "pending"
  | "ready"
  | "running"
  | "waiting_for_approval"
  | "completed"
  | "failed"
  | "retrying"
  | "cancelled"
  | "blocked";

export type WorkflowStatus =
  | "created"
  | "planning"
  | "ready"
  | "running"
  | "waiting_for_approval"
  | "completed"
  | "failed"
  | "cancelled";

export interface WorkflowPendingApproval {
  tool_name: string;
  arguments: Record<string, unknown>;
  call_id: string;
  description: string;
  decision: "approved" | "rejected" | null;
}

export interface WorkflowTask {
  id: string;
  description: string;
  status: TaskStatus;
  dependencies: string[];
  expected_outcome: string;
  tools: string[];
  attempts: number;
  result_summary: string | null;
  error: string | null;
  pending_approval: WorkflowPendingApproval | null;
}

export interface WorkflowEvent {
  seq: number;
  at: string;
  kind: string;
  message: string;
  task_id: string | null;
}

/** Phase 5 workflow as returned by /api/workflows. The list endpoint omits `events`. */
export interface Workflow {
  id: string;
  title: string;
  request: string;
  status: WorkflowStatus;
  tasks: WorkflowTask[];
  events?: WorkflowEvent[];
  failure: string | null;
  summary: string | null;
  result: string | null;
  created_at: string;
  updated_at: string;
<<<<<<< HEAD
  completed_at?: string | null;
  total_tasks: number;
  completed_tasks: number;
  /** Phase 8: set when a proactive task started the workflow (null/absent for chat and API workflows). */
  origin?: WorkflowOrigin | null;
}

/** Phase 8: which proactive task started a workflow, and the permission profile it runs under. */
export interface WorkflowOrigin {
  kind: string;
  task_id: string | null;
  task_name: string | null;
  trigger: "schedule" | "condition" | "manual" | string | null;
  execution_id: number | null;
  strict: boolean;
  excluded_tools: string[];
}

// ---- Phase 8: proactive tasks -------------------------------------------------------------

export type ProactiveKind = "scheduled" | "monitor";
export type ProactiveMode = "agent" | "workflow" | "notify";
export type ScheduleKind = "once" | "daily" | "weekly" | "interval";
export type ExecutionStatus =
  | "pending"
  | "running"
  | "waiting_for_approval"
  | "completed"
  | "failed"
  | "cancelled"
  | "skipped"
  | "timed_out"
  | "interrupted";

export interface ProactiveSchedule {
  kind: ScheduleKind;
  at?: string | null;
  time?: string | null;
  /** 0 = Monday ... 6 = Sunday. */
  days?: number[];
  every_minutes?: number | null;
  start_at?: string | null;
  end_at?: string | null;
}

export interface ProactiveCondition {
  type: string;
  params: Record<string, unknown>;
}

export interface ProactivePermissions {
  read_only: boolean;
  allow_computer: boolean;
}

export interface ProactiveExecution {
  id: number;
  task_id: string;
  trigger: "schedule" | "condition" | "manual";
  trigger_key: string;
  scheduled_for: string | null;
  status: ExecutionStatus;
  workflow_id: string | null;
  detail: string | null;
  result: string | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
}

export interface ProactiveTask {
  id: string;
  name: string;
  kind: ProactiveKind;
  instructions: string;
  mode: ProactiveMode;
  schedule: ProactiveSchedule | null;
  condition: ProactiveCondition | null;
  check_interval_seconds: number | null;
  timezone: string;
  permissions: ProactivePermissions;
  enabled: boolean;
  state: "active" | "completed" | "failed";
  max_runs: number | null;
  cooldown_seconds: number;
  max_failures: number;
  run_count: number;
  failure_count: number;
  next_run_at: string | null;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  last_checked_at: string | null;
  last_triggered_at: string | null;
  created_at: string;
  updated_at: string;
  /** Server-written one-liner, e.g. "Daily at 08:00 (Asia/Kolkata)". */
  description: string;
  active_execution: ProactiveExecution | null;
  /** Only on GET /api/proactive/tasks/{id}. */
  executions?: ProactiveExecution[];
}

export interface ProactiveNotification {
  id: number;
  kind: string;
  severity: "info" | "success" | "warning" | "error";
  title: string;
  body: string;
  task_id: string | null;
  execution_id: number | null;
  workflow_id: string | null;
  /** A reminder ALFRED should also say aloud (absent on notifications from an older backend). */
  speak?: boolean;
  created_at: string;
  acknowledged_at: string | null;
}

export interface ConditionInfo {
  type: string;
  label: string;
  description: string;
  external: boolean;
  one_shot: boolean;
  params: { properties?: Record<string, unknown>; required?: string[] };
}

export interface ProactiveCounts {
  tasks: number;
  enabled: number;
  monitors: number;
  running: number;
  waiting: number;
  unread: number;
  latest_notification: number;
}

/** GET /api/proactive/status: `enabled: false` (with `detail`) without PostgreSQL. */
export interface ProactiveStatus {
  enabled: boolean;
  detail?: string;
  tick_seconds?: number;
  default_timezone?: string;
  computer_enabled?: boolean;
  limits?: Record<string, number>;
  counts?: ProactiveCounts;
  conditions?: ConditionInfo[];
  scheduler_running?: boolean;
  scheduler_error?: string | null;
}

/** POST /api/proactive/tasks body (PATCH sends the same fields, all optional). */
export interface ProactiveTaskBody {
  name: string;
  kind?: ProactiveKind;
  instructions: string;
  mode: ProactiveMode;
  schedule?: ProactiveSchedule | null;
  condition?: ProactiveCondition | null;
  check_interval_minutes?: number | null;
  timezone?: string | null;
  permissions: ProactivePermissions;
  enabled?: boolean;
  max_runs?: number | null;
  cooldown_minutes?: number;
=======
  total_tasks: number;
  completed_tasks: number;
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
}

// ---- Phase 6: images ---------------------------------------------------------------------

/** An uploaded image as returned by POST /api/images (held in server memory for a limited time). */
export interface ImageInfo {
  id: string;
  name: string;
  media_type: string;
  width: number;
  height: number;
  size_bytes: number;
  expires_in_seconds: number;
}

/** What the server accepts (GET /api/images/limits). */
export interface ImageLimits {
  accepted_types: string[];
  max_upload_bytes: number;
  max_images_per_message: number;
  retention_seconds: number;
}

/** An image in the composer: uploading, then ready (it has a server id). */
export interface ImageAttachment {
  key: string;
  name: string;
  previewUrl: string;
  status: "uploading" | "ready";
  id?: string;
}

/** A ready image handed from the composer to the conversation. */
export interface SentImage {
  id: string;
  name: string;
  previewUrl: string;
}

/** An image in the Workspace (GET /api/images/workspace): held in server memory until removed or expired. */
export interface WorkspaceImage extends ImageInfo {
  /** The uploaded file's format (PNG, JPEG, WEBP, GIF); `media_type` is the cleaned copy's. */
  source_type: string;
  uploaded_at: string;
  selected: boolean;
}
