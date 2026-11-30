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
  arguments: Record<string, unknown>;
  call_id: string;
  /** Speakable summary of the action, e.g. "I can save that note". */
  description?: string;
}

export interface ChatResponse {
  session_id: string;
  response: string;
  trace: TraceStep[];
  pending_confirmation: PendingConfirmation | null;
  iterations_used: number;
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
  /** Tool name for tool events, or a short label for memory/error/vision events. */
  name: string;
  kind: "tool" | "memory" | "error" | "vision";
  status: ActivityStatus;
  approval?: ActivityApproval;
  detail?: string;
  /** Measured tool execution time (backend), when reported. */
  durationMs?: number;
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
  total_tasks: number;
  completed_tasks: number;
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
