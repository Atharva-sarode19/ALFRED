import { useState } from "react";
import type { NotificationDelivery } from "../hooks/useNotificationDelivery";
import { PERMISSION_LABEL, permissionHelp } from "../utils/notifications";
import "./NotificationSettings.css";

interface NotificationSettingsProps {
  delivery: NotificationDelivery;
}

/** Notification preferences, in the History sheet below Proactive tasks (same collapsible style). */
export function NotificationSettings({ delivery }: NotificationSettingsProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const { prefs, permission } = delivery;
  const summary = [prefs.inApp && "In-app", prefs.desktop && "Desktop", prefs.sound && "Sound", prefs.speak && "Spoken"].filter(Boolean).join(", ") || "Off";
  const blocked = permission === "denied" || permission === "unsupported";

  const toggleDesktop = async (on: boolean) => {
    setBusy(true);
    setResult(null);
    await delivery.setDesktop(on);
    setBusy(false);
  };

  return (
    <section className="notify-settings">
      <button type="button" className="notify-settings__toggle" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <span>Notifications</span>
        <span className="notify-settings__summary">{summary}</span>
      </button>

      {open && (
        <div className="notify-settings__body">
          <label className="notify-settings__check">
            <input type="checkbox" checked={prefs.inApp} onChange={(e) => delivery.setInApp(e.target.checked)} />
            <span>In-app notifications: show new notifications on screen</span>
          </label>

          <label className="notify-settings__check">
            <input
              type="checkbox"
              checked={prefs.desktop && permission === "granted"}
              disabled={busy || (blocked && !prefs.desktop)}
              onChange={(e) => void toggleDesktop(e.target.checked)}
            />
            <span>Desktop notifications: also notify through the system when ALFRED is not in focus</span>
          </label>
          <p className="notify-settings__note">
            Browser permission: <strong>{PERMISSION_LABEL[permission]}</strong>. {permissionHelp(permission)}
          </p>

          <label className="notify-settings__check">
            <input type="checkbox" checked={prefs.sound} onChange={(e) => delivery.setSound(e.target.checked)} />
            <span>Sound: a short, quiet chime when a new notification arrives</span>
          </label>

          <label className="notify-settings__check">
            <input type="checkbox" checked={prefs.speak} onChange={(e) => delivery.setSpeak(e.target.checked)} />
            <span>Speak reminders: ALFRED also says a reminder aloud when it comes due</span>
          </label>
          {prefs.speak && (
            <p className="notify-settings__note">
              The browser only allows audio after you have clicked or pressed a key in this page once; after that,
              reminders are spoken on their own while ALFRED is open. If speaking fails, the notification still appears.
            </p>
          )}

          <div className="notify-settings__actions">
            <button type="button" onClick={() => setResult(delivery.sendTest())}>
              Send test notification
            </button>
            {result && <span className="notify-settings__result">{result}</span>}
          </div>

          <p className="notify-settings__note">
            Alerts arrive while ALFRED is open in a tab or window, also in the background (the browser may check a
            background tab less often, so allow up to about a minute). Nothing is delivered while ALFRED is closed;
            notifications created meanwhile appear when you open it again. All notifications stay in Activity until
            you dismiss them there. Desktop notifications show reminder text but not task results.
          </p>
        </div>
      )}
    </section>
  );
}
