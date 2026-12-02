import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { ActivityPanel } from "./components/ActivityPanel";
import { ControlBar, type PanelId } from "./components/ControlBar";
import { MemoryIndicator } from "./components/MemoryIndicator";
import { NotificationSettings } from "./components/NotificationSettings";
import { NotificationToasts } from "./components/NotificationToasts";
import { NotificationsPanel } from "./components/NotificationsPanel";
import { TextComposer } from "./components/TextComposer";
import { HistoryPanel } from "./components/HistoryPanel";
import { OrbitalCore } from "./components/OrbitalCore";
import { ProactivePanel } from "./components/ProactivePanel";
import { WorkflowProgress } from "./components/WorkflowProgress";
import { WorkspacePanel } from "./components/WorkspacePanel";
import { useAlfred } from "./hooks/useAlfred";
import { useMemoryStatus } from "./hooks/useMemoryStatus";
import { useNotificationDelivery } from "./hooks/useNotificationDelivery";
import { useOrbKeyboard } from "./hooks/useOrbKeyboard";
import { useProactive } from "./hooks/useProactive";
import { useWorkflows } from "./hooks/useWorkflows";
import { OrbController } from "./orb/orbController";
import { activityIndicator, focusWorkflow, workflowStatusLine } from "./utils/workflow";
import "./App.css";

const STATE_LABEL: Record<string, string> = {
  idle: "Press the orb to speak with ALFRED",
  listening: "Listening…",
  processing: "Reading back what you said",
  thinking: "Thinking…",
  executing: "Working…",
  speaking: "Speaking…",
  error: "Something went wrong",
};

export default function App() {
  // One controller shared by the orb renderer and every input that steers it.
  const controllerRef = useRef<OrbController | null>(null);
  if (controllerRef.current === null) controllerRef.current = new OrbController();
  const controller = controllerRef.current;

  const alfred = useAlfred(controller);
  const [panel, setPanel] = useState<PanelId | null>(null);
  const [section, setSection] = useState<"workspace" | "tasks" | "notifications" | null>(null);
  const [sectionAnchor, setSectionAnchor] = useState({ centerX: 720, top: 76 });
  const [clock, setClock] = useState("");
  const memory = useMemoryStatus(alfred.refreshKey, alfred.recallKey);
  // Phase 8: proactive tasks run in the background; their changes also refresh the workflow previews.
  const proactive = useProactive(alfred.refreshKey, alfred.announceScheduled);
  const workflows = useWorkflows(alfred.refreshKey + proactive.changeKey, alfred.state === "thinking" || proactive.running);
  const [focusTaskId, setFocusTaskId] = useState<string | null>(null);
  const clearFocusTask = useCallback(() => setFocusTaskId(null), []);

  const panelRef = useRef<PanelId | null>(null);
  panelRef.current = panel ?? (section ? "history" : null);
  const closePanel = useCallback(() => setPanel(null), []);
  const togglePanel = useCallback((id: PanelId) => setPanel((open) => (open === id ? null : id)), []);
  const toggleMainPanel = useCallback((id: PanelId) => { setSection(null); togglePanel(id); }, [togglePanel]);
  const sheetOpen = panel === "history";
  const activateSection = useCallback((id: "workspace" | "tasks" | "notifications", element?: HTMLElement | null) => {
    if (element) {
      const rect = element.getBoundingClientRect();
      setSectionAnchor({ centerX: rect.left + rect.width / 2, top: rect.bottom + 6 });
    }
    setPanel(null);
    setSection((current) => current === id ? null : id);
  }, []);
  const openProactiveTask = useCallback((taskId: string) => {
    setFocusTaskId(taskId);
    activateSection("tasks", document.getElementById("section-tasks"));
  }, [activateSection]);
  // New notifications alert the user (toast, optional desktop notification and sound); they stay in Activity.
  const openActivity = useCallback(() => { setSection(null); setPanel("activity"); }, []);
  const delivery = useNotificationDelivery(proactive.status, {
    onOpen: openActivity,
    compact: alfred.pendingConfirmation !== null || alfred.errorMessage !== null,
    // Reminders are spoken only while no voice interaction is under way (listening, thinking, working, speaking).
    voiceBusy: alfred.state !== "idle" && alfred.state !== "error",
  });

  // Finished workflows stop being previewed once the user has looked at them (Activity open) or starts talking.
  const { acknowledgeFinished } = workflows;
  useEffect(() => {
    if (panel === "activity" || section === "notifications" || alfred.state === "listening") acknowledgeFinished();
  }, [panel, section, alfred.state, acknowledgeFinished]);

  // Escape closes an open panel first; it only cancels the running interaction when none is open.
  useOrbKeyboard(controller, () => {
    if (panelRef.current) return;
    alfred.cancelInteraction();
  });

  useEffect(() => {
    if (!panel && !section) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") { closePanel(); setSection(null); }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [panel, section, closePanel]);

  useEffect(() => {
    const tick = () => setClock(new Date().toLocaleTimeString([], { hour12: false }));
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, []);

  const handleCorePress = async () => {
    if (alfred.state === "idle" || alfred.state === "error") {
      await alfred.startListening();
    } else if (alfred.state === "listening") {
      await alfred.stopListeningAndSend();
    } else {
      alfred.cancelInteraction(); // pressing the orb while it works or speaks stops it
    }
  };

  // ---- status text -----------------------------------------------------
  const previewed = focusWorkflow(workflows.attention);
  const workflowLine = workflowStatusLine(alfred.state, previewed, alfred.pendingConfirmation !== null);
  const headline = workflowLine?.headline ?? alfred.state.toUpperCase();
  const subline = workflowLine ? workflowLine.subline : (STATE_LABEL[alfred.state] ?? "");

  return (
    <div
      className={`app-shell ${alfred.pendingConfirmation || alfred.errorMessage ? "app-shell--prompt" : ""} ${
        previewed ? "app-shell--workflow" : ""
      }`}
    >
      <header className="app-shell__header">
        <p className="app-shell__brand">
          A.L.F.R.E.D. <span>· voice</span>
        </p>
        <nav className="app-shell__sections" aria-label="Workspace sections">
          <button id="section-workspace" type="button" aria-expanded={section === "workspace"} onClick={(event) => activateSection("workspace", event.currentTarget)}>Workspace</button>
          <button id="section-tasks" type="button" aria-expanded={section === "tasks"} onClick={(event) => activateSection("tasks", event.currentTarget)}>Proactive Tasks</button>
          <button id="section-notifications" type="button" aria-expanded={section === "notifications"} onClick={(event) => activateSection("notifications", event.currentTarget)}>Notifications{(proactive.unread > 0 || alfred.pendingConfirmation || workflows.needsApproval) && <span aria-label="Attention needed" />}</button>
        </nav>
        <div className="app-shell__meta">
          <MemoryIndicator indicator={memory.indicator} />
          <p className="app-shell__clock">{clock}</p>
        </div>
      </header>

      <main className="app-shell__stage">
        <OrbitalCore state={alfred.state} onPress={handleCorePress} controller={controller} />
        <p className="app-shell__state-label">{headline}</p>
        <p className="app-shell__sub-label">{subline}</p>

        {previewed && !panel && !section && <WorkflowProgress workflow={previewed} />}

        {alfred.errorMessage && (
          <div className="error-banner">
            <p>{alfred.errorMessage}</p>
            <button type="button" onClick={alfred.dismissError}>
              Dismiss
            </button>
          </div>
        )}
      </main>

      <NotificationToasts
        toasts={delivery.toasts}
        queued={delivery.queued}
        attended={delivery.attended}
        speechBlocked={delivery.speechBlocked}
        onDismiss={delivery.dismiss}
        onOpen={openActivity}
      />

      {(panel || section) && <div className="app-shell__backdrop" onClick={() => { closePanel(); setSection(null); }} aria-hidden="true" />}

      <ControlBar open={panel} onToggle={toggleMainPanel}
        attention={alfred.pendingConfirmation !== null || workflows.needsApproval || proactive.needsApproval}
        activity={activityIndicator(workflows.attention) ?? (proactive.unread > 0 ? "notice" : null)}
      />

      <TextComposer open={panel === "text"} onSend={alfred.sendTextMessage} onClose={closePanel} />

      <ActivityPanel
        open={panel === "activity"}
        events={alfred.activity}
        busy={alfred.state === "thinking"}
        onClose={closePanel}
      />

      <HistoryPanel open={sheetOpen} entries={alfred.ledger} busy={alfred.state === "thinking" || alfred.state === "processing"} onClose={closePanel} onResume={closePanel} />
      <div className="app-shell__top-panel-host" aria-hidden={!section} style={{ "--section-left": `${sectionAnchor.centerX}px`, "--section-top": `${sectionAnchor.top}px` } as CSSProperties}>
        <WorkspacePanel open={section === "workspace"} refreshKey={alfred.refreshKey} memory={memory.status} onAskImage={alfred.askAboutWorkspaceImage} onClose={() => setSection(null)} />
        <ProactivePanel open={section === "tasks"} proactive={proactive} focusTaskId={focusTaskId} onFocusHandled={clearFocusTask} onClose={() => setSection(null)} />
        <NotificationsPanel open={section === "notifications"} notifications={proactive.notifications} pending={alfred.pendingConfirmation} onApprove={alfred.confirmPendingTool} onReject={alfred.declinePendingTool} workflows={workflows} onAcknowledge={(id) => void proactive.acknowledge(id)} onAcknowledgeAll={() => void proactive.acknowledgeAll()} onOpenTask={openProactiveTask} onClose={() => setSection(null)}>
          <NotificationSettings delivery={delivery} />
        </NotificationsPanel>
      </div>
    </div>
  );
}
