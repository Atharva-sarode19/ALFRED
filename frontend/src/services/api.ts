<<<<<<< HEAD
import type {
  ChatResponse,
  FileInfo,
  ImageInfo,
  ImageLimits,
  MemoryStatus,
  ProactiveExecution,
  ProactiveNotification,
  ProactiveStatus,
  ProactiveTask,
  ProactiveTaskBody,
  Reminder,
  ScheduledConfirmation,
  TraceStep,
  Workflow,
  WorkspaceImage,
} from "../types";
=======
import type { ChatResponse, FileInfo, ImageInfo, ImageLimits, MemoryStatus, Reminder, TraceStep, Workflow, WorkspaceImage } from "../types";
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
import { chatRequestBody } from "../utils/images";
import { stripMarkdown } from "../utils/markdown";

const configuredApiBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim();
export const API_BASE_URL = (configuredApiBaseUrl || "http://127.0.0.1:8001").replace(/\/+$/, "");

console.info("[ALFRED] API base URL:", API_BASE_URL);

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
    this.name = "ApiError";
  }
}

async function readErrorDetail(response: Response): Promise<string> {
  try {
    const body = await response.json();
    return body?.detail ?? response.statusText;
  } catch {
    return response.statusText;
  }
}

export async function sendChatMessage(
  message: string,
  sessionId: string | null,
  signal?: AbortSignal,
  imageIds: string[] = [],
<<<<<<< HEAD
  workspaceImageIds: string[] = [],
  /** Phase 8: when the user submitted the message (ISO 8601), recorded in the History. */
  submittedAt?: string
): Promise<ChatResponse> {
  const url = `${API_BASE_URL}/api/chat`;
  const body = { ...chatRequestBody(message, sessionId, imageIds, workspaceImageIds), ...(submittedAt ? { submitted_at: submittedAt } : {}) };
=======
  workspaceImageIds: string[] = []
): Promise<ChatResponse> {
  const url = `${API_BASE_URL}/api/chat`;
  const body = chatRequestBody(message, sessionId, imageIds, workspaceImageIds);
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
  console.info("[ALFRED] /api/chat request URL:", url);
  console.info("[ALFRED] /api/chat request body:", body);

  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    console.error("[ALFRED] /api/chat network/CORS request failed:", { url, error });
    throw new ApiError(
      `Could not reach ${url}. Check the frontend API URL, backend status, and CORS settings. ${error instanceof Error ? error.message : String(error)}`,
      0
    );
  }

  console.info("[ALFRED] /api/chat status:", response.status);
  const data = await response.json();
  console.info("[ALFRED] /api/chat response:", data);
  const agentErrors = Array.isArray(data?.trace)
    ? data.trace.filter((step: { stage?: string }) => step?.stage === "error")
    : [];
  if (agentErrors.length > 0) {
    console.error("[ALFRED] /api/chat returned HTTP success with an agent error:", {
      response: data.response,
      trace: agentErrors,
    });
  }

  if (!response.ok) {
    const detail = data?.detail ?? response.statusText;
    throw new ApiError(
      typeof detail === "string" ? detail : JSON.stringify(detail),
      response.status
    );
  }
  if (typeof data?.response !== "string") {
    throw new ApiError("The chat API returned HTTP success without a response field.", response.status);
  }

  return data as ChatResponse;
}

export async function transcribeAudio(blob: Blob, signal?: AbortSignal): Promise<string> {
  const url = `${API_BASE_URL}/api/voice/transcribe`;
  const form = new FormData();
  const mimeType = blob.type.split(";")[0].toLowerCase();
  const extensionByMimeType: Record<string, string> = {
    "audio/webm": "webm",
    "audio/mp4": "m4a",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/mpeg": "mp3",
  };
  const extension = extensionByMimeType[mimeType] ?? "webm";
  const fileName = `recording.${extension}`;
  form.append("audio", blob, fileName);
  console.info("[ALFRED] STT request:", {
    url,
    fileName,
    mimeType: blob.type || "unknown",
    bytes: blob.size,
  });

  let response: Response;
  try {
    response = await fetch(url, { method: "POST", body: form, signal });
  } catch (error) {
    if (isAbortError(error)) throw error;
    console.error("[ALFRED] STT network/CORS request failed:", { url, error });
    throw new ApiError(
      `Could not reach ${url}. Check the frontend API URL, backend status, and CORS settings. ${error instanceof Error ? error.message : String(error)}`,
      0
    );
  }
  console.info("[ALFRED] STT status:", response.status);
  const data = await response.json();
  if (!response.ok) {
    const detail = data?.detail ?? response.statusText;
    throw new ApiError(
      typeof detail === "string" ? detail : JSON.stringify(detail),
      response.status
    );
  }

  const text = data?.text;
  if (typeof text !== "string") {
    throw new ApiError("The transcription API returned HTTP success without a text field.", response.status);
  }
  console.info("[ALFRED] STT result:", text);
  return text;
}

export async function synthesizeSpeech(text: string, signal?: AbortSignal): Promise<Blob> {
  const spokenText = stripMarkdown(text);
  const url = `${API_BASE_URL}/api/voice/synthesize`;
  const body = { text: spokenText };
  console.info("[ALFRED] TTS request:", { url, body });

  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    console.error("[ALFRED] TTS network/CORS request failed:", { url, error });
    throw new ApiError(
      `Could not reach ${url}. Check the frontend API URL, backend status, and CORS settings. ${error instanceof Error ? error.message : String(error)}`,
      0
    );
  }
  console.info("[ALFRED] TTS status:", response.status);
  if (!response.ok) {
    throw new ApiError(await readErrorDetail(response), response.status);
  }
  const audio = await response.blob();
  console.info("[ALFRED] TTS audio response:", {
    contentType: audio.type,
    bytes: audio.size,
  });
  return audio;
}

/** fetch + JSON for the Phase 3 endpoints, with the same error shape as the calls above. */
async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    if (isAbortError(error)) throw error;
    console.error(`[ALFRED] ${path} network/CORS request failed:`, { url, error });
    throw new ApiError(
      `Could not reach ${url}. Check the frontend API URL, backend status, and CORS settings. ${error instanceof Error ? error.message : String(error)}`,
      0
    );
  }
  if (!response.ok) {
    throw new ApiError(await readErrorDetail(response), response.status);
  }
  return (await response.json()) as T;
}

/**
 * Answer the action the server is waiting on. The server runs (or declines)
 * exactly the call it stored -- the client cannot pre-approve anything.
 */
<<<<<<< HEAD
export function confirmAction(sessionId: string, approve: boolean, signal?: AbortSignal, callId?: string): Promise<ChatResponse> {
  return requestJson<ChatResponse>("/api/chat/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    // `call_id` names the prompt the user actually saw: the server applies the answer only if it is still that one.
    body: JSON.stringify({ session_id: sessionId, approve, ...(callId ? { call_id: callId } : {}) }),
=======
export function confirmAction(sessionId: string, approve: boolean, signal?: AbortSignal): Promise<ChatResponse> {
  return requestJson<ChatResponse>("/api/chat/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, approve }),
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
    signal,
  });
}

/** Drop the action waiting for confirmation without running it (silent: no model call). */
export function cancelPending(sessionId: string): Promise<{ cancelled: boolean }> {
  return requestJson<{ cancelled: boolean }>("/api/chat/cancel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
  });
}

/** Phase 7: stop computer actions in progress (the request in flight is also aborted by the caller). */
export function cancelComputerActions(): Promise<{ cancelled: boolean; trace: TraceStep[] }> {
  return requestJson<{ cancelled: boolean; trace: TraceStep[] }>("/api/computer/cancel", { method: "POST" });
}

export function uploadFile(file: File): Promise<FileInfo> {
  const form = new FormData();
  form.append("file", file);
  return requestJson<FileInfo>("/api/files/upload", { method: "POST", body: form });
}

export function listFiles(): Promise<FileInfo[]> {
  return requestJson<FileInfo[]>("/api/files");
}

export function listReminders(): Promise<Reminder[]> {
  return requestJson<Reminder[]>("/api/reminders?scope=upcoming");
}

export function getMemoryStatus(signal?: AbortSignal): Promise<MemoryStatus> {
  return requestJson<MemoryStatus>("/api/memory/status", { signal });
}

export async function deleteFile(fileId: string): Promise<void> {
  const url = `${API_BASE_URL}/api/files/${encodeURIComponent(fileId)}`;
  let response: Response;
  try {
    response = await fetch(url, { method: "DELETE" });
  } catch (error) {
    throw new ApiError(`Could not reach the server to remove the document. ${error instanceof Error ? error.message : ""}`.trim(), 0);
  }
  if (!response.ok) throw new ApiError(await readErrorDetail(response), response.status);
}

// ---- Phase 5: workflows ------------------------------------------------------------------
const JSON_HEADERS = { "Content-Type": "application/json" };

export function listWorkflows(signal?: AbortSignal): Promise<Workflow[]> {
  return requestJson<Workflow[]>("/api/workflows?limit=10", { signal });
}

export function getWorkflow(id: string, signal?: AbortSignal): Promise<Workflow> {
  return requestJson<Workflow>(`/api/workflows/${encodeURIComponent(id)}`, { signal });
}

function workflowAction(id: string, action: string, body: Record<string, unknown> = {}): Promise<Workflow> {
  return requestJson<Workflow>(`/api/workflows/${encodeURIComponent(id)}/${action}`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

/** Approve or reject exactly the call shown to the user (`callId` guards against a stale view). */
export function answerWorkflowApproval(id: string, approve: boolean, taskId: string, callId: string): Promise<Workflow> {
  return workflowAction(id, approve ? "approve" : "reject", { task_id: taskId, call_id: callId });
}

export function cancelWorkflow(id: string): Promise<Workflow> {
  return workflowAction(id, "cancel");
}

export function resumeWorkflow(id: string, retryFailed = false): Promise<Workflow> {
  return workflowAction(id, "resume", { retry_failed: retryFailed });
}

// ---- Phase 6: images ---------------------------------------------------------------------

export function getImageLimits(signal?: AbortSignal): Promise<ImageLimits> {
  return requestJson<ImageLimits>("/api/images/limits", { signal });
}

/** Upload one image; the server validates and cleans it and returns its id for `sendChatMessage`. */
export function uploadImage(file: File, signal?: AbortSignal): Promise<ImageInfo> {
  const form = new FormData();
  form.append("image", file, file.name || "image");
  return requestJson<ImageInfo>("/api/images", { method: "POST", body: form, signal });
}

/** Remove an uploaded image that was not sent (best effort: an unknown or expired id is not an error). */
export async function deleteImage(imageId: string): Promise<void> {
  const url = `${API_BASE_URL}/api/images/${encodeURIComponent(imageId)}`;
  const response = await fetch(url, { method: "DELETE" });
  if (!response.ok && response.status !== 404) throw new ApiError(await readErrorDetail(response), response.status);
}

// ---- Workspace images ----------------------------------------------------------------------

export function listWorkspaceImages(signal?: AbortSignal): Promise<WorkspaceImage[]> {
  return requestJson<WorkspaceImage[]>("/api/images/workspace", { signal });
}

/** Upload one image to the Workspace; the server validates and cleans it exactly as for the composer. */
export function uploadWorkspaceImage(file: File): Promise<WorkspaceImage> {
  const form = new FormData();
  form.append("image", file, file.name || "image");
  return requestJson<WorkspaceImage>("/api/images/workspace", { method: "POST", body: form });
}

/** The cleaned image as held by the server (thumbnails and the viewer). */
export function workspaceImageUrl(imageId: string): string {
  return `${API_BASE_URL}/api/images/workspace/${encodeURIComponent(imageId)}/content`;
}

export function selectWorkspaceImage(imageId: string, selected: boolean, exclusive = false): Promise<WorkspaceImage> {
  return requestJson<WorkspaceImage>(`/api/images/workspace/${encodeURIComponent(imageId)}/select`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ selected, exclusive }),
  });
}

export async function deleteWorkspaceImage(imageId: string): Promise<void> {
  const url = `${API_BASE_URL}/api/images/workspace/${encodeURIComponent(imageId)}`;
  let response: Response;
  try {
    response = await fetch(url, { method: "DELETE" });
  } catch (error) {
    throw new ApiError(`Could not reach the server to remove the image. ${error instanceof Error ? error.message : ""}`.trim(), 0);
  }
  if (!response.ok) throw new ApiError(await readErrorDetail(response), response.status);
}
<<<<<<< HEAD

// ---- Phase 8: proactive tasks and notifications -------------------------------------------

const proactiveTask = (id: string, suffix = "") => `/api/proactive/tasks/${encodeURIComponent(id)}${suffix}`;

export function getProactiveStatus(signal?: AbortSignal): Promise<ProactiveStatus> {
  return requestJson<ProactiveStatus>("/api/proactive/status", { signal });
}

export function listProactiveTasks(signal?: AbortSignal): Promise<ProactiveTask[]> {
  return requestJson<ProactiveTask[]>("/api/proactive/tasks", { signal });
}

export function getProactiveTask(id: string, signal?: AbortSignal): Promise<ProactiveTask> {
  return requestJson<ProactiveTask>(proactiveTask(id), { signal });
}

export function createProactiveTask(body: ProactiveTaskBody): Promise<ProactiveTask & { confirmation?: ScheduledConfirmation | null }> {
  return requestJson<ProactiveTask & { confirmation?: ScheduledConfirmation | null }>("/api/proactive/tasks", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function updateProactiveTask(id: string, body: Partial<ProactiveTaskBody>): Promise<ProactiveTask> {
  return requestJson<ProactiveTask>(proactiveTask(id), { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export async function deleteProactiveTask(id: string): Promise<void> {
  const url = `${API_BASE_URL}${proactiveTask(id)}`;
  let response: Response;
  try {
    response = await fetch(url, { method: "DELETE" });
  } catch (error) {
    throw new ApiError(`Could not reach the server to delete the task. ${error instanceof Error ? error.message : ""}`.trim(), 0);
  }
  if (!response.ok) throw new ApiError(await readErrorDetail(response), response.status);
}

export function setProactiveTaskEnabled(id: string, enabled: boolean): Promise<ProactiveTask> {
  return requestJson<ProactiveTask>(proactiveTask(id, enabled ? "/enable" : "/disable"), { method: "POST" });
}

export function runProactiveTask(id: string): Promise<{ task: ProactiveTask; execution: ProactiveExecution | null }> {
  return requestJson(proactiveTask(id, "/run"), { method: "POST" });
}

export function cancelProactiveRun(id: string): Promise<ProactiveExecution> {
  return requestJson<ProactiveExecution>(proactiveTask(id, "/cancel"), { method: "POST" });
}

export function listProactiveNotifications(unreadOnly = true, signal?: AbortSignal): Promise<ProactiveNotification[]> {
  return requestJson<ProactiveNotification[]>(`/api/proactive/notifications?unread=${unreadOnly}&limit=20`, { signal });
}

/** Unread notifications newer than `afterId`, oldest first (the delivery cursor; see utils/notifications.ts). */
export function listNotificationsAfter(afterId: number, limit = 50, signal?: AbortSignal): Promise<ProactiveNotification[]> {
  return requestJson<ProactiveNotification[]>(`/api/proactive/notifications?unread=true&after_id=${afterId}&limit=${limit}`, { signal });
}

export function acknowledgeNotification(id: number): Promise<{ acknowledged: number }> {
  return requestJson(`/api/proactive/notifications/${id}/ack`, { method: "POST" });
}

export function acknowledgeAllNotifications(): Promise<{ acknowledged: number }> {
  return requestJson("/api/proactive/notifications/ack-all", { method: "POST" });
}
=======
>>>>>>> 0897fff2d16031a981254d21bd3a71ce1a2160cc
