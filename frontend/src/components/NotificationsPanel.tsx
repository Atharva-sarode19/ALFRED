import { useEffect, useState } from "react";
import type { PendingConfirmation, ProactiveNotification } from "../types";
import type { WorkflowsController } from "../hooks/useWorkflows";
import type { ReactNode } from "react";
import { formatLocal, notificationTone } from "../utils/proactive";
import { pendingTask } from "../utils/workflow";
import { permissionPrompt } from "../utils/permission";
import { PermissionCard } from "./PermissionCard";
import { WorkflowCard } from "./WorkflowCard";
import "./NotificationsPanel.css";

interface Props {
  open: boolean;
  notifications: ProactiveNotification[];
  pending: PendingConfirmation | null;
  onApprove: () => void;
  onReject: () => void;
  workflows: WorkflowsController;
  onAcknowledge: (id: number) => void;
  onAcknowledgeAll: () => void;
  onOpenTask?: (id: string) => void;
  onClose: () => void;
  children?: ReactNode;
}

export function NotificationsPanel({ open, notifications, pending, onApprove, onReject, workflows, onAcknowledge, onAcknowledgeAll, onOpenTask, onClose, children }: Props) {
  const options = [
    ...(pending ? [{ key: "permission", title: "Permission request", detail: permissionPrompt(pending).summary, kind: "permission" as const }] : []),
    ...workflows.workflows.map((workflow) => ({ key: `workflow:${workflow.id}`, title: workflow.title || workflow.request, detail: `${pendingTask(workflow) ? "Approval needed" : "Workflow"} · ${workflow.status.replace(/_/g, " ")}`, kind: "workflow" as const })),
    ...notifications.map((item) => ({ key: `notification:${item.id}`, title: item.title, detail: item.body || "Notification from ALFRED", kind: "notification" as const })),
  ];
  const [selectedKey, setSelectedKey] = useState<string | null>(options[0]?.key ?? null);
  useEffect(() => { if (!options.some((option) => option.key === selectedKey)) setSelectedKey(options[0]?.key ?? null); }, [notifications, pending, workflows.workflows, selectedKey]);
  const selected = selectedKey?.startsWith("notification:") ? notifications.find((item) => `notification:${item.id}` === selectedKey) ?? null : null;
  const selectedWorkflow = selectedKey?.startsWith("workflow:") ? workflows.workflows.find((item) => `workflow:${item.id}` === selectedKey) ?? null : null;
  const selectedPermission = selectedKey === "permission" && pending !== null;
  const approvalCount = Number(Boolean(pending)) + workflows.workflows.filter((item) => Boolean(pendingTask(item))).length;
  return <section className={`notifications-panel ${open ? "notifications-panel--open" : ""}`} aria-hidden={!open} aria-label="Notifications">
    <header className="notifications-panel__head"><div><h2>Notifications</h2><span>{notifications.length} unread{approvalCount ? ` · ${approvalCount} approval${approvalCount === 1 ? "" : "s"}` : ""}</span></div><button type="button" onClick={onClose} aria-label="Close notifications" tabIndex={open ? 0 : -1}>×</button></header>
    <div className="notifications-panel__layout">
      <aside className="notifications-panel__rail"><div className="notifications-panel__rail-head"><span>RECENT</span><button type="button" disabled={!notifications.length} onClick={onAcknowledgeAll}>Dismiss all</button></div>
        {options.length ? <ul role="listbox" aria-label="Recent notifications and approvals">{options.map((option) => <li key={option.key}><button type="button" role="option" aria-selected={selectedKey === option.key} className={selectedKey === option.key ? "is-selected" : ""} onClick={() => setSelectedKey(option.key)}><span className={`notifications-panel__mark notifications-panel__mark--${option.kind}`} aria-hidden="true"/><span className="notifications-panel__summary"><strong>{option.title}</strong><span>{option.detail}</span></span>{option.kind === "notification" && <time dateTime={notifications.find((n) => `notification:${n.id}` === option.key)?.created_at}>{formatLocal(notifications.find((n) => `notification:${n.id}` === option.key)?.created_at)}</time>}</button></li>)}</ul> : <p className="notifications-panel__empty">No notifications or approval requests.</p>}
      </aside>
      <article className="notifications-panel__detail"><div className="notifications-panel__content">
        {selected ? <><header><div><h3>{selected.title}</h3><time dateTime={selected.created_at}>{formatLocal(selected.created_at)}</time></div><span>{notificationTone(selected).toUpperCase()}</span></header><p>{selected.body || "No additional details."}</p><footer>{selected.task_id && onOpenTask && <button type="button" onClick={() => onOpenTask(selected.task_id!)}>View task</button>}<button type="button" onClick={() => onAcknowledge(selected.id)}>Dismiss notification</button></footer></> : selectedPermission ? <><header><div><h3>Permission request</h3><span>Awaiting your decision</span></div></header><PermissionCard pending={pending!} onConfirm={onApprove} onCancel={onReject}/></> : selectedWorkflow ? <><header><div><h3>{selectedWorkflow.title || selectedWorkflow.request}</h3><span>{selectedWorkflow.status.replace(/_/g, " ")}</span></div></header><WorkflowCard workflow={selectedWorkflow} onApprove={() => workflows.answerApproval(selectedWorkflow, true)} onReject={() => workflows.answerApproval(selectedWorkflow, false)} onCancel={() => workflows.cancel(selectedWorkflow)} onResume={(retryFailed) => workflows.resume(selectedWorkflow, retryFailed)} onDismiss={() => workflows.dismiss(selectedWorkflow.id)}/></> : <div className="notifications-panel__empty-detail">Select a notification or approval to see its details.</div>}
        {workflows.actionError && <p role="alert" className="notifications-panel__error">{workflows.actionError}</p>}
        {children && <div className="notifications-panel__settings">{children}</div>}
      </div></article>
    </div>
  </section>;
}
