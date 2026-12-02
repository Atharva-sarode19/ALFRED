import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { listNotificationsAfter } from "../services/api";
import { ReminderVoice } from "../audio/reminderVoice";
import type { ProactiveNotification, ProactiveStatus } from "../types";
import {
  Chime,
  DesktopNotifier,
  EMPTY_QUEUE,
  NotificationSync,
  PREF_KEYS,
  DEFAULT_PREFS,
  desktopBatch,
  dismissToast,
  enqueueToasts,
  fillQueue,
  readPermission,
  requestDesktopPermission,
  shouldPlaySound,
  shouldShowDesktop,
  testNotification,
  toastsFor,
  type AudioLike,
  type DesktopPermission,
  type KeyValueStorage,
  type NotificationApi,
  type NotificationPrefs,
  type ToastQueue,
} from "../utils/notifications";
import { SpeechQueue, reminderSpeech, shouldSpeak } from "../utils/speech";
import { usePersistentFlag } from "./usePersistentFlag";

function notificationApi(): NotificationApi | null {
  if (typeof window === "undefined" || !("Notification" in window) || window.isSecureContext === false) return null;
  return window.Notification as unknown as NotificationApi;
}

function audioFactory(): (() => AudioLike) | null {
  const w = window as unknown as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext };
  const Ctor = w.AudioContext ?? w.webkitAudioContext;
  return Ctor ? () => new Ctor() as unknown as AudioLike : null;
}

function localStore(): KeyValueStorage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

const isFocused = () => document.visibilityState === "visible" && document.hasFocus();
/** Delivery diagnostics in the browser console (only on events, never on every poll). */
const log = (message: string, detail?: unknown) =>
  detail === undefined ? console.info("[ALFRED notifications]", message) : console.info("[ALFRED notifications]", message, detail);
/** One toast at a time on short screens or while a prompt is on screen; otherwise up to three. */
const maxVisibleFor = (compact: boolean) => (compact || window.innerHeight < 640 ? 1 : 3);

interface PresentOptions {
  live: boolean;
  overflow?: boolean;
  forced?: boolean;
}

/**
 * Turns notifications the backend creates into alerts: in-app toasts, optional desktop notifications and an optional
 * sound. It rides on `useProactive`'s status poll (whose `latest_notification` moves when one is created) and only
 * fetches when something new exists. Preferences persist in localStorage, like the app's other flags.
 */
export function useNotificationDelivery(status: ProactiveStatus | null, options: { onOpen: () => void; compact: boolean; voiceBusy?: boolean }) {
  const [inApp, setInApp] = usePersistentFlag(PREF_KEYS.inApp, DEFAULT_PREFS.inApp);
  const [desktop, setDesktopPref] = usePersistentFlag(PREF_KEYS.desktop, DEFAULT_PREFS.desktop);
  const [sound, setSoundPref] = usePersistentFlag(PREF_KEYS.sound, DEFAULT_PREFS.sound);
  const [speak, setSpeakPref] = usePersistentFlag(PREF_KEYS.speak, DEFAULT_PREFS.speak);
  const prefs = useMemo<NotificationPrefs>(() => ({ inApp, desktop, sound, speak }), [inApp, desktop, sound, speak]);
  const [speechBlocked, setSpeechBlocked] = useState(false);
  const [permission, setPermission] = useState<DesktopPermission>(() => readPermission(notificationApi()));
  const [queue, setQueue] = useState<ToastQueue>(EMPTY_QUEUE);
  // Toasts only count down while someone can see them (tab visible, window focused).
  const [attended, setAttended] = useState(() => isFocused());

  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const permissionRef = useRef(permission);
  permissionRef.current = permission;
  const onOpenRef = useRef(options.onOpen);
  onOpenRef.current = options.onOpen;
  const maxRef = useRef(maxVisibleFor(options.compact));
  const mountedRef = useRef(false);
  const lastSoundRef = useRef<number | null>(null);

  const syncRef = useRef<NotificationSync | null>(null);
  if (syncRef.current === null) {
    syncRef.current = new NotificationSync({ fetchAfter: (after, limit) => listNotificationsAfter(after, limit), storage: localStore(), log });
  }
  const desktopRef = useRef<DesktopNotifier | null>(null);
  if (desktopRef.current === null) {
    desktopRef.current = new DesktopNotifier(notificationApi(), () => {
      window.focus();
      onOpenRef.current();
    });
  }
  const chimeRef = useRef<Chime | null>(null);
  if (chimeRef.current === null) chimeRef.current = new Chime(audioFactory());
  // Spoken reminders: their own audio element and a queue (one at a time, each id once, never during a voice interaction).
  const voiceBusyRef = useRef(options.voiceBusy ?? false);
  voiceBusyRef.current = options.voiceBusy ?? false;
  const voiceRef = useRef<ReminderVoice | null>(null);
  const speechRef = useRef<SpeechQueue | null>(null);
  if (speechRef.current === null) {
    speechRef.current = new SpeechQueue({
      play: (text) => {
        if (voiceRef.current === null) voiceRef.current = new ReminderVoice();
        return voiceRef.current.play(text);
      },
      canSpeak: () => prefsRef.current.speak && !voiceBusyRef.current,
      storage: localStore(),
      log,
      onChange: (state) => setSpeechBlocked(state.blocked && state.pending > 0),
    });
  }

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      desktopRef.current?.dispose();
      chimeRef.current?.dispose();
      voiceRef.current?.dispose();
      voiceRef.current = null;
    };
  }, []);

  const present = useCallback((fresh: ProactiveNotification[], { live, overflow = false, forced = false }: PresentOptions) => {
    const sync = syncRef.current!;
    const p = prefsRef.current;
    if (p.inApp) {
      const toasts = toastsFor(fresh, overflow);
      setQueue((q) => enqueueToasts(q, toasts, maxRef.current));
      fresh.forEach((n) => sync.mark(n.id, "presented"));
      log(`queued ${toasts.length} toast(s) for [${fresh.map((n) => n.id).join(", ")}]`);
    } else {
      log(`in-app toasts are off; [${fresh.map((n) => n.id).join(", ")}] only in Activity`);
    }
    // A catch-up right after loading is shown in ALFRED only: no desktop notification and no sound for history.
    // Every open tab shows the toast; the desktop notification and the sound happen once, in the first tab to claim.
    const alerts = forced ? fresh : live ? sync.claimAlerts(fresh) : [];
    if (alerts.length > 0 && shouldShowDesktop(p, permissionRef.current, { focused: isFocused(), forced })) {
      const shown = desktopBatch(alerts, overflow).map((c) => desktopRef.current!.show(c)).includes("shown");
      alerts.forEach((n) => sync.mark(n.id, shown ? "desktop_shown" : "desktop_failed"));
      log(shown ? "desktop notification shown" : "desktop notification failed; the toast remains");
    } else {
      fresh.forEach((n) => sync.mark(n.id, "desktop_skipped"));
    }
    const now = Date.now();
    if (alerts.length > 0 && shouldPlaySound(p, true, lastSoundRef.current, now) && chimeRef.current!.play()) lastSoundRef.current = now;
    // Only reminders flagged for speech are said (never every notification), once each, even with the toast off.
    if (p.speak) {
      const spoken = fresh.filter((n) => forced || shouldSpeak(n, live, now));
      if (spoken.length > 0) speechRef.current!.enqueue(spoken.map((n) => ({ id: n.id, text: reminderSpeech(n) })));
    }
  }, []);

  // Every status poll: cheap when nothing is new (no request); a failed fetch is retried on the next poll.
  const latest = status?.enabled ? status.counts?.latest_notification : undefined;
  useEffect(() => {
    if (latest === undefined) return;
    void syncRef.current!.sync(latest).then((result) => {
      if (result && mountedRef.current) present(result.fresh, result);
    });
  }, [status, latest, present]);

  // Permission can change in the browser's site settings while ALFRED is open; attention follows focus/visibility.
  useEffect(() => {
    const refresh = () => {
      setPermission(readPermission(notificationApi()));
      setAttended(isFocused());
    };
    window.addEventListener("focus", refresh);
    window.addEventListener("blur", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.removeEventListener("focus", refresh);
      window.removeEventListener("blur", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);

  // Browsers only allow audio after a user gesture: prepare the chime and the reminder voice on the next click or
  // key press (once is enough: after that reminders are spoken without further prompting).
  useEffect(() => {
    if (!sound && !speak) return;
    const unlock = () => {
      if (sound) chimeRef.current?.unlock();
      if (speak) {
        if (voiceRef.current === null) voiceRef.current = new ReminderVoice();
        voiceRef.current.unlock();
        speechRef.current?.unblock();
      }
    };
    window.addEventListener("pointerdown", unlock);
    window.addEventListener("keydown", unlock);
    return () => {
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
    };
  }, [sound, speak]);

  // A voice interaction ended (or speaking was switched on): say what was waiting.
  useEffect(() => {
    if (!options.voiceBusy && speak) speechRef.current?.resume();
  }, [options.voiceBusy, speak]);

  useEffect(() => {
    const update = () => {
      maxRef.current = maxVisibleFor(options.compact);
      setQueue((q) => fillQueue(q, maxRef.current));
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [options.compact]);

  const dismiss = useCallback((key: string) => {
    setQueue((q) => {
      const item = [...q.visible, ...q.queued].find((t) => t.key === key);
      if (item?.id != null) syncRef.current!.mark(item.id, "dismissed");
      return dismissToast(q, key, maxRef.current);
    });
  }, []);

  /** Only from a user action: asks the browser the first time; stays off unless permission is granted. */
  const setDesktop = useCallback(
    async (on: boolean) => {
      if (!on) {
        setDesktopPref(false);
        return;
      }
      const answer = await requestDesktopPermission(notificationApi());
      setPermission(answer);
      setDesktopPref(answer === "granted");
    },
    [setDesktopPref]
  );

  const setSound = useCallback(
    (on: boolean) => {
      setSoundPref(on);
      if (on) chimeRef.current?.unlock(); // this click is the gesture that allows audio
    },
    [setSoundPref]
  );

  const setSpeak = useCallback(
    (on: boolean) => {
      setSpeakPref(on);
      if (on) {
        // this click is the gesture that allows reminder speech
        if (voiceRef.current === null) voiceRef.current = new ReminderVoice();
        voiceRef.current.unlock();
      } else {
        speechRef.current?.clear();
      }
    },
    [setSpeakPref]
  );

  /** A local test notification through the same path (not stored on the server); says where it was delivered. */
  const sendTest = useCallback((): string => {
    chimeRef.current?.unlock();
    if (prefsRef.current.speak) {
      if (voiceRef.current === null) voiceRef.current = new ReminderVoice();
      voiceRef.current.unlock(); // the click on "Send test notification" is the gesture
    }
    const p = prefsRef.current;
    present([testNotification(Date.now())], { live: true, forced: true });
    const where = [
      p.inApp && "in ALFRED",
      p.desktop && permissionRef.current === "granted" && "on the desktop",
      p.sound && "with a sound",
      p.speak && "spoken aloud",
    ].filter(Boolean);
    return where.length ? `Sent ${where.join(", ")}.` : "Every alert is switched off: notifications only appear in Activity.";
  }, [present]);

  return {
    prefs,
    permission,
    setInApp,
    setDesktop,
    setSound,
    setSpeak,
    speechBlocked,
    sendTest,
    toasts: queue.visible,
    queued: queue.queued.length,
    attended,
    dismiss,
    open: () => onOpenRef.current(),
  };
}

export type NotificationDelivery = ReturnType<typeof useNotificationDelivery>;
