import { useCallback, useEffect, useRef, useState } from "react";
import {
  acknowledgeAllNotifications,
  acknowledgeNotification,
  cancelProactiveRun,
  createProactiveTask,
  deleteProactiveTask,
  getProactiveStatus,
  listProactiveNotifications,
  listProactiveTasks,
  runProactiveTask,
  setProactiveTaskEnabled,
  updateProactiveTask,
} from "../services/api";
import type { ProactiveNotification, ProactiveStatus, ProactiveTask, ProactiveTaskBody, ScheduledConfirmation } from "../types";
import { sortNotifications } from "../utils/proactive";

/** Idle: one small status request every 20 s. While a proactive run is in progress: every 4 s. */
const POLL_MS = 20_000;
const ACTIVE_POLL_MS = 4_000;
const DISABLED_POLL_MS = 60_000;

/**
 * Phase 8: proactive tasks and notifications as the backend reports them. Only the status counts are polled;
 * tasks and notifications are re-read when those counts change (or after the user acts), and `changeKey`
 * moves so the workflow previews refresh too.
 */
export function useProactive(refreshKey: number, onScheduled?: (confirmation: ScheduledConfirmation) => void) {
  // Latest callback without re-creating the actions below on every render.
  const onScheduledRef = useRef(onScheduled);
  onScheduledRef.current = onScheduled;
  const [status, setStatus] = useState<ProactiveStatus | null>(null);
  const [tasks, setTasks] = useState<ProactiveTask[]>([]);
  const [notifications, setNotifications] = useState<ProactiveNotification[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const [changeKey, setChangeKey] = useState(0);
  const signature = useRef("");

  const loadDetails = useCallback(async (signal?: AbortSignal) => {
    const [loadedTasks, loadedNotes] = await Promise.all([listProactiveTasks(signal), listProactiveNotifications(true, signal)]);
    setTasks(loadedTasks);
    setNotifications(sortNotifications(loadedNotes));
  }, []);

  const poll = useCallback(
    async (signal?: AbortSignal, force = false) => {
      try {
        const next = await getProactiveStatus(signal);
        setStatus(next);
        if (!next.enabled) {
          setTasks([]);
          setNotifications([]);
          return;
        }
        const c = next.counts;
        const sig = c ? [c.tasks, c.enabled, c.running, c.waiting, c.unread, c.latest_notification].join(":") : "";
        if (force || sig !== signature.current) {
          signature.current = sig;
          await loadDetails(signal);
          setChangeKey((key) => key + 1);
        }
      } catch {
        /* backend unreachable, or an older backend without /api/proactive: keep what we have */
      }
    },
    [loadDetails]
  );

  const running = (status?.counts?.running ?? 0) > 0;
  const interval = status && !status.enabled ? DISABLED_POLL_MS : running ? ACTIVE_POLL_MS : POLL_MS;

  useEffect(() => {
    const controller = new AbortController();
    void poll(controller.signal);
    const id = setInterval(() => void poll(controller.signal), interval);
    // Coming back (tab shown again, network restored) checks at once instead of waiting for the next tick.
    const wake = () => {
      if (document.visibilityState === "visible") void poll(controller.signal);
    };
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);
    return () => {
      controller.abort();
      clearInterval(id);
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
    };
  }, [poll, refreshKey, interval]);

  const refresh = useCallback(() => poll(undefined, true), [poll]);

  /** Run a user action, report its error (if any) and re-read everything. Resolves to whether it succeeded. */
  const act = useCallback(
    async (action: () => Promise<unknown>): Promise<boolean> => {
      setActionError(null);
      try {
        await action();
        return true;
      } catch (err) {
        setActionError(err instanceof Error ? err.message : "That action failed.");
        return false;
      } finally {
        await refresh();
      }
    },
    [refresh]
  );

  return {
    enabled: status?.enabled ?? false,
    status,
    tasks,
    notifications,
    unread: status?.counts?.unread ?? notifications.length,
    running,
    needsApproval: notifications.some((n) => n.kind === "approval_required"),
    actionError,
    clearError: () => setActionError(null),
    changeKey,
    refresh,
    // Only a task the server has saved comes back with a confirmation; a failed create throws and says nothing.
    create: (body: ProactiveTaskBody) =>
      act(async () => {
        const created = await createProactiveTask(body);
        if (created.confirmation) onScheduledRef.current?.(created.confirmation);
      }),
    update: (id: string, body: Partial<ProactiveTaskBody>) => act(() => updateProactiveTask(id, body)),
    remove: (id: string) => act(() => deleteProactiveTask(id)),
    setEnabled: (id: string, enabled: boolean) => act(() => setProactiveTaskEnabled(id, enabled)),
    runNow: (id: string) => act(() => runProactiveTask(id)),
    cancelRun: (id: string) => act(() => cancelProactiveRun(id)),
    acknowledge: (id: number) => act(() => acknowledgeNotification(id)),
    acknowledgeAll: () => act(() => acknowledgeAllNotifications()),
  };
}

export type ProactiveController = ReturnType<typeof useProactive>;
