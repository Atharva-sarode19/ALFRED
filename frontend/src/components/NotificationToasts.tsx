import { useEffect, useState } from "react";
import { notificationTone } from "../utils/proactive";
import { startAutoDismiss, type ToastItem } from "../utils/notifications";
import "./NotificationToasts.css";

interface NotificationToastsProps {
  toasts: ToastItem[];
  /** Waiting behind the visible ones. */
  queued: number;
  /** ALFRED is visible and focused: only then do toasts count down to auto-dismissal. */
  attended?: boolean;
  /** A reminder is waiting to be spoken but the browser has not allowed audio yet (needs one click). */
  speechBlocked?: boolean;
  onDismiss: (key: string) => void;
  /** Open the Activity panel, where the notification stays until dismissed there. */
  onOpen: () => void;
}

const MARK = { ok: "✓", fail: "✕", wait: "◉", info: "·" } as const;

function Toast({ toast, attended = true, onDismiss, onOpen }: { toast: ToastItem } & Omit<NotificationToastsProps, "toasts" | "queued" | "speechBlocked">) {
  const [paused, setPaused] = useState(false);
  const { key, durationMs } = toast;

  // Auto-dismiss (restarted after hover or keyboard focus leaves, or when the user comes back); approvals stay.
  useEffect(
    () => startAutoDismiss({ key, durationMs }, onDismiss, window, attended && !paused),
    [key, durationMs, paused, attended, onDismiss]
  );

  const tone = notificationTone(toast);
  const urgent = tone === "fail" || toast.kind === "approval_required";
  return (
    <li
      className={`toast toast--${tone}`}
      role={urgent ? "alert" : "status"}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <span className="toast__mark" aria-hidden="true">
        {MARK[tone]}
      </span>
      <div className="toast__body">
        <p className="toast__label">{toast.label}</p>
        <p className="toast__title">{toast.title}</p>
        {toast.body && <p className="toast__text">{toast.body}</p>}
        {toast.kind !== "test" && (
          <div className="toast__actions">
            <button
              type="button"
              onClick={() => {
                onOpen();
                onDismiss(key);
              }}
            >
              {toast.kind === "approval_required" ? "Review" : "View"}
            </button>
          </div>
        )}
      </div>
      <button type="button" className="toast__close" onClick={() => onDismiss(key)} aria-label="Dismiss notification">
        <svg viewBox="0 0 16 16" width="10" height="10" aria-hidden="true" focusable="false">
          <path d="M3 3l10 10M13 3L3 13" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      </button>
    </li>
  );
}

/** In-app alerts for new notifications, top right under the header (clear of the control bar and prompts). */
export function NotificationToasts({ toasts, queued, attended, speechBlocked, onDismiss, onOpen }: NotificationToastsProps) {
  if (toasts.length === 0) return null;
  return (
    <section className="toasts" aria-label="New notifications" aria-live="polite">
      <ol className="toasts__list">
        {toasts.map((toast) => (
          <Toast key={toast.key} toast={toast} attended={attended} onDismiss={onDismiss} onOpen={onOpen} />
        ))}
      </ol>
      {queued > 0 && <p className="toasts__more">+{queued} more</p>}
      {speechBlocked && <p className="toasts__more">Click anywhere in ALFRED to let it speak reminders.</p>}
    </section>
  );
}
