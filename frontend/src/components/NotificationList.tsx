import type { ProactiveNotification } from "../types";
import { formatLocal, notificationTone } from "../utils/proactive";
import "./NotificationList.css";

interface NotificationListProps {
  notifications: ProactiveNotification[];
  onAcknowledge: (id: number) => void;
  onAcknowledgeAll: () => void;
  /** Open the task in the Proactive tasks panel (History sheet). */
  onOpenTask?: (taskId: string) => void;
}

const MARK = { ok: "✓", fail: "✕", wait: "◉", info: "·" } as const;
const SHOWN = 5;

/** Phase 8: unread notifications from proactive tasks, at the top of the Activity panel. */
export function NotificationList({ notifications, onAcknowledge, onAcknowledgeAll, onOpenTask }: NotificationListProps) {
  if (notifications.length === 0) return null;
  const shown = notifications.slice(0, SHOWN);
  return (
    <section className="notes" aria-label="Notifications">
      <header className="notes__head">
        <p className="notes__label">Notifications</p>
        <button type="button" className="notes__link" onClick={onAcknowledgeAll}>
          Dismiss all
        </button>
      </header>
      <ul className="notes__list">
        {shown.map((n) => {
          const tone = notificationTone(n);
          return (
            <li key={n.id} className={`notes__item notes__item--${tone}`}>
              <span className="notes__mark" aria-hidden="true">
                {MARK[tone]}
              </span>
              <div className="notes__body">
                <p className="notes__title">
                  {n.title}
                  <time className="notes__time" dateTime={n.created_at}>
                    {" · "}
                    {formatLocal(n.created_at)}
                  </time>
                </p>
                {n.body && <p className="notes__text">{n.body}</p>}
                <div className="notes__actions">
                  {n.task_id && onOpenTask && (
                    <button type="button" onClick={() => onOpenTask(n.task_id!)}>
                      View task
                    </button>
                  )}
                  <button type="button" onClick={() => onAcknowledge(n.id)}>
                    Dismiss
                  </button>
                </div>
              </div>
            </li>
          );
        })}
      </ul>
      {notifications.length > SHOWN && <p className="notes__more">and {notifications.length - SHOWN} more</p>}
    </section>
  );
}
