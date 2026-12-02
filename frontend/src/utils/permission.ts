/**
 * What the user sees when ALFRED asks permission: one natural-language summary and the standard question.
 *
 * The raw tool arguments in a permission payload are internal (the server holds the exact call and runs only
 * that one), so nothing here ever reads them. Free of React and browser globals so it runs under `node --test`.
 */
import type { PendingConfirmation } from "../types.ts";

export const CONFIRMATION_PHRASE = "Shall I go ahead, Sir?";

/** True for text that is (or ends with) serialized data: a JSON object or array, or a `tool {...}` dump. */
export function looksSerialized(text: string): boolean {
  const t = text.trim();
  if (t === "") return false;
  if (/^[{[]/.test(t) && /[}\]]$/.test(t)) return true;
  // key/value pairs in quotes: {"a": 1} style fragments, however they are wrapped
  return /"[A-Za-z_][\w-]*"\s*:/.test(t);
}

/** Remove any JSON object/array that parses from `text` (a stray tool-argument dump), keeping the sentences around it. */
export function stripSerialized(text: string): string {
  let out = text;
  for (let start = 0; start < out.length; start++) {
    const open = out[start];
    if (open !== "{" && open !== "[") continue;
    const close = open === "{" ? "}" : "]";
    // try the longest candidate first: the last matching closer in the string
    for (let end = out.lastIndexOf(close); end > start; end = out.lastIndexOf(close, end - 1)) {
      const candidate = out.slice(start, end + 1);
      try {
        const parsed: unknown = JSON.parse(candidate);
        if (parsed !== null && typeof parsed === "object") {
          out = `${out.slice(0, start)}${out.slice(end + 1)}`;
          start -= 1;
          break;
        }
      } catch {
        /* not JSON: try a shorter candidate */
      }
    }
  }
  return out.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").replace(/[ \t]{2,}/g, " ").trim();
}

/** "reminders" -> "reminders", "web_search" -> "web search": a readable tool name for the fallback summary. */
function readableTool(name: string): string {
  return name.replace(/[_-]+/g, " ").trim() || "that";
}

/**
 * The concise, human-readable description of the requested action ("I can set a reminder to call the doctor for
 * Friday at 19:00"), without a trailing full stop. Serialized or missing descriptions fall back to a plain
 * sentence naming the tool, never the arguments.
 */
export function describeAction(pending: Pick<PendingConfirmation, "tool_name" | "description">): string {
  const raw = (pending.description ?? "").replace(/\s+/g, " ").trim().replace(/[.!?\s]+$/u, "");
  if (raw !== "" && !looksSerialized(raw)) return raw;
  return `I can run the ${readableTool(pending.tool_name)} tool`;
}

export interface PermissionPrompt {
  /** The action in words. */
  summary: string;
  /** Always the standard wording. */
  question: string;
}

export function permissionPrompt(pending: Pick<PendingConfirmation, "tool_name" | "description">): PermissionPrompt {
  return { summary: describeAction(pending), question: CONFIRMATION_PHRASE };
}

/**
 * The text of ALFRED's reply as shown (and spoken) for a turn. While a permission prompt is open, any serialized
 * data that slipped into the reply is removed; the sentences, including the confirmation question, are kept.
 */
export function replyText(response: string, pending: PendingConfirmation | null): string {
  if (!pending) return response;
  const cleaned = stripSerialized(response);
  return cleaned === "" ? `${describeAction(pending)}. ${CONFIRMATION_PHRASE}` : cleaned;
}
