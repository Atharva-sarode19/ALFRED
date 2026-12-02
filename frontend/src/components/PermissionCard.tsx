import type { PendingConfirmation } from "../types";
import { permissionPrompt } from "../utils/permission";

interface PermissionCardProps {
  pending: PendingConfirmation;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * ALFRED asking permission: the action in words, then the standard question. The tool's raw arguments are internal
 * (the server holds the exact call and runs only that one), so they are never read here, let alone printed.
 */
export function PermissionCard({ pending, onConfirm, onCancel }: PermissionCardProps) {
  const { summary, question } = permissionPrompt(pending);
  return (
    <div className="confirm-card" role="group" aria-label="Permission request">
      <p className="confirm-card__summary">{summary}.</p>
      <p className="confirm-card__question">{question}</p>
      <div className="confirm-card__actions">
        <button type="button" onClick={onConfirm}>
          Confirm
        </button>
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}
