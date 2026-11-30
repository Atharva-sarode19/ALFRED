import type { ImageAttachment, ImageLimits, TraceStep } from "../types";

/** Phase 6. Mirrors the server defaults until GET /api/images/limits answers; the server always re-checks everything. */
export const DEFAULT_IMAGE_LIMITS: ImageLimits = {
  accepted_types: ["image/png", "image/jpeg", "image/webp", "image/gif"],
  max_upload_bytes: 10 * 1024 * 1024,
  max_images_per_message: 4,
  retention_seconds: 1800,
};

export const IMAGE_ACCEPT = DEFAULT_IMAGE_LIMITS.accepted_types.join(",");

/** Spoken replies to an image message stop after about this many characters (a transcription can be long). */
export const VISUAL_SPEECH_LIMIT = 600;

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  const mb = bytes / (1024 * 1024);
  return `${Number.isInteger(mb) ? mb : mb.toFixed(1)} MB`;
}

/** Why a picked file cannot be attached, or null if it can. A file with no browser type is left to the server's content check. */
export function checkImageFile(
  file: { name: string; type: string; size: number },
  limits: ImageLimits,
  attached: number
): string | null {
  const name = file.name || "The image";
  if (attached >= limits.max_images_per_message) {
    return `You can attach up to ${limits.max_images_per_message} images to one message.`;
  }
  if (file.type && !limits.accepted_types.includes(file.type.toLowerCase())) {
    return `${name}: unsupported type. Use a PNG, JPEG, WebP or GIF image.`;
  }
  if (file.size === 0) return `${name} is empty.`;
  if (file.size > limits.max_upload_bytes) return `${name} is larger than ${formatBytes(limits.max_upload_bytes)}.`;
  return null;
}

export const isUploading = (items: ImageAttachment[]): boolean => items.some((item) => item.status === "uploading");

export const readyImages = (items: ImageAttachment[]): ImageAttachment[] =>
  items.filter((item) => item.status === "ready" && Boolean(item.id));

/** Send needs text or at least one ready image, and nothing still uploading. */
export function canSend(text: string, items: ImageAttachment[]): boolean {
  if (isUploading(items)) return false;
  return text.trim().length > 0 || readyImages(items).length > 0;
}

/** The /api/chat body. A text-only request is exactly what it always was; image ids are added only when present. */
export function chatRequestBody(
  message: string,
  sessionId: string | null,
  imageIds: string[] = [],
  workspaceImageIds: string[] = []
): { message: string; session_id: string | null; image_ids?: string[]; workspace_image_ids?: string[] } {
  const body: { message: string; session_id: string | null; image_ids?: string[]; workspace_image_ids?: string[] } =
    imageIds.length > 0 ? { message, session_id: sessionId, image_ids: imageIds } : { message, session_id: sessionId };
  if (workspaceImageIds.length > 0) body.workspace_image_ids = workspaceImageIds;
  return body;
}

/** A short reason an upload failed, from the HTTP status (0 = unreachable) and the server's message. */
export function uploadErrorMessage(status: number, detail: string): string {
  if (status === 0) return "the server could not be reached.";
  if (status === 404 || status === 405) return "image upload is not available on this server.";
  return detail.trim() || "the upload failed.";
}

/** Image files in a paste or drop; anything else is left to the browser. */
export function imageFilesFrom(data: Pick<DataTransfer, "files"> | null): File[] {
  if (!data?.files) return [];
  return Array.from(data.files).filter((file) => file.type.startsWith("image/"));
}

// ---- Workspace images ----------------------------------------------------------------------

/** Mirrors the server's MAX_WORKSPACE_IMAGES; the server enforces it. */
export const MAX_WORKSPACE_IMAGES = 20;

/** Why a picked file cannot be added to the Workspace, or null if it can (`held`: images already there). */
export function checkWorkspaceImageFile(
  file: { name: string; type: string; size: number },
  limits: ImageLimits,
  held: number
): string | null {
  if (held >= MAX_WORKSPACE_IMAGES) return `The Workspace holds up to ${MAX_WORKSPACE_IMAGES} images. Remove one to add another.`;
  return checkImageFile(file, limits, 0);
}

/** "expires in 24 min", "expires in under a minute", "expired". */
export function expiryLabel(secondsLeft: number): string {
  if (secondsLeft <= 0) return "expired";
  if (secondsLeft < 60) return "expires in under a minute";
  return `expires in ${Math.round(secondsLeft / 60)} min`;
}

/** The backend used a Workspace image for this turn (the spoken reply is then shortened like any image answer). */
export const usedWorkspaceImage = (trace: TraceStep[]): boolean => trace.some((step) => step.stage === "workspace_image");

/** ALFRED asked which Workspace image was meant (a voice turn then listens for the answer). */
export const askedWhichImage = (trace: TraceStep[]): boolean => trace.some((step) => step.stage === "workspace_image_choice");

/** What ALFRED says aloud after an image message: a short answer in full, a long one (a transcription) only its start. */
export function spokenVisualReply(text: string, limit = VISUAL_SPEECH_LIMIT): string {
  const clean = text.trim();
  if (clean.length <= limit) return clean;
  const head = clean.slice(0, limit);
  const sentenceEnd = Math.max(head.lastIndexOf(". "), head.lastIndexOf("? "), head.lastIndexOf("! "), head.lastIndexOf("\n"));
  const cut = (sentenceEnd >= limit * 0.4 ? head.slice(0, sentenceEnd + 1) : head.slice(0, Math.max(head.lastIndexOf(" "), 1))).trim();
  return `${cut}${/[.!?]$/.test(cut) ? "" : "…"} The full answer is in your conversation history.`;
}
